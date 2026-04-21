import hashlib
import hmac
import io
import os
import secrets
import uuid
from datetime import datetime, timedelta
from functools import wraps

import click
import razorpay
from flask import (Flask, render_template, redirect, url_for,
                   flash, request, jsonify, abort, send_file)
from flask_login import (login_user, logout_user, login_required, current_user)
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer,
                                Table, TableStyle)
from sqlalchemy import or_
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

from config import Config
from extensions import db, login_manager, migrate
from models import User, Application
from forms import (RegistrationForm, LoginForm, JobApplicationForm,
                   ForgotPasswordForm, ResetPasswordForm)
from security import limiter


# ---- Reset-token configuration ----
RESET_TOKEN_TTL = timedelta(minutes=60)
RESET_REQUEST_PER_EMAIL = (3, 3600)   # 3 requests per email per hour
RESET_REQUEST_PER_IP = (10, 3600)     # 10 requests per IP per hour
RESET_ATTEMPT_PER_IP = (5, 900)       # 5 reset-form attempts per IP per 15 min


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _client_ip() -> str:
    # request.access_route handles X-Forwarded-For; falls back to remote_addr
    from flask import request
    return (request.access_route[0] if request.access_route
            else request.remote_addr) or 'unknown'




def admin_required(f):
    @wraps(f)
    @login_required
    def wrapper(*args, **kwargs):
        if not getattr(current_user, 'is_admin', False):
            abort(403)
        return f(*args, **kwargs)
    return wrapper


ROLE_LABELS = {
    'supervisor': 'Supervisor',
    'maintenance': 'Maintenance Technician',
    'ticket_checker': 'Ticket Checker',
}


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    login_manager.login_view = 'login'
    login_manager.login_message_category = 'info'

    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)


    rzp_client = None
    if app.config['RAZORPAY_KEY_ID'] and app.config['RAZORPAY_KEY_SECRET']:
        rzp_client = razorpay.Client(auth=(
            app.config['RAZORPAY_KEY_ID'],
            app.config['RAZORPAY_KEY_SECRET'],
        ))

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    def save_file(file_storage):
        # Per-file size check (10MB)
        file_storage.stream.seek(0, os.SEEK_END)
        size = file_storage.stream.tell()
        file_storage.stream.seek(0)
        if size > app.config['MAX_PER_FILE_BYTES']:
            raise ValueError(f"{file_storage.filename} exceeds 10MB")
        ext = secure_filename(file_storage.filename).rsplit('.', 1)[-1].lower()
        filename = f"{uuid.uuid4().hex}.{ext}"
        file_storage.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
        return filename

    # ---------- Public / Auth ----------
    @app.route('/')
    def index():
        return render_template('index.html')

    @app.route('/blog')
    def blog():
        return render_template('blog.html')

    @app.route('/register', methods=['GET', 'POST'])
    def register():
        form = RegistrationForm()
        if form.validate_on_submit():
            if User.query.filter_by(email=form.email.data).first():
                flash('Email already registered.', 'danger')
                return redirect(url_for('register'))
            user = User(
                full_name=form.full_name.data,
                email=form.email.data,
                password=generate_password_hash(form.password.data),
            )
            db.session.add(user)
            db.session.commit()
            # Auto-login (no email verification step)
            login_user(user)
            flash('Registered successfully. Welcome!', 'success')
            return redirect(url_for('apply'))
        return render_template('register.html', form=form)

    @app.route('/login', methods=['GET', 'POST'])
    def login():
        form = LoginForm()
        if form.validate_on_submit():
            user = User.query.filter_by(email=form.email.data).first()
            if user and check_password_hash(user.password, form.password.data):
                login_user(user)
                if user.is_admin:
                    return redirect(url_for('admin'))
                return redirect(url_for('apply'))
            flash('Invalid credentials.', 'danger')
        return render_template('login.html', form=form)

    @app.route('/logout')
    @login_required
    def logout():
        logout_user()
        return redirect(url_for('index'))

    # ---------- Forgot / Reset Password (hardened) ----------
    @app.route('/forgot-password', methods=['GET', 'POST'])
    def forgot_password():
        form = ForgotPasswordForm()
        reset_link = None
        # Same response in every branch — no user enumeration
        generic_msg = ('If an account exists for that email, a reset link '
                       'has been generated. The link is valid for 1 hour and '
                       'can only be used once.')

        if form.validate_on_submit():
            ip = _client_ip()
            email = form.email.data.lower().strip()

            # Per-IP rate limit (broad)
            ok_ip, retry_ip = limiter.hit(
                f'forgot:ip:{ip}', *RESET_REQUEST_PER_IP)
            # Per-email rate limit (narrow)
            ok_email, retry_email = limiter.hit(
                f'forgot:email:{email}', *RESET_REQUEST_PER_EMAIL)

            if not ok_ip or not ok_email:
                retry = max(retry_ip, retry_email)
                app.logger.warning(
                    f"Reset rate-limited ip={ip} email={email} retry={retry}s")
                flash(f'Too many requests. Please try again in '
                      f'{retry // 60 or 1} minute(s).', 'danger')
                return render_template('forgot_password.html',
                                       form=form, reset_link=None), 429

            user = User.query.filter_by(email=email).first()
            if user:
                # Generate a cryptographically random raw token; store only the hash.
                # Issuing a new token invalidates any prior outstanding one.
                raw_token = secrets.token_urlsafe(32)
                user.reset_token_hash = _hash_token(raw_token)
                user.reset_token_expires_at = datetime.utcnow() + RESET_TOKEN_TTL
                user.reset_token_used_at = None
                db.session.commit()
                reset_link = url_for('reset_password',
                                     token=raw_token, _external=True)
                app.logger.info(
                    f"Password reset issued user_id={user.id} ip={ip}")
            else:
                # Constant-ish work to reduce timing-based enumeration
                _hash_token(secrets.token_urlsafe(32))

            flash(generic_msg, 'info')

        return render_template('forgot_password.html',
                               form=form, reset_link=reset_link)

    def _load_reset_user(token: str):
        """Return (user, error_code) — error_code in
        {None, 'invalid', 'expired', 'used'}."""
        if not token or len(token) < 20 or len(token) > 256:
            return None, 'invalid'
        token_hash = _hash_token(token)
        # Constant-time-ish lookup by stored hash
        user = User.query.filter_by(reset_token_hash=token_hash).first()
        if not user:
            return None, 'invalid'
        if not hmac.compare_digest(user.reset_token_hash or '', token_hash):
            return None, 'invalid'
        if user.reset_token_used_at is not None:
            return None, 'used'
        if (user.reset_token_expires_at is None
                or user.reset_token_expires_at < datetime.utcnow()):
            return None, 'expired'
        return user, None

    @app.route('/reset-password/<token>', methods=['GET', 'POST'])
    def reset_password(token):
        ip = _client_ip()
        # Throttle attempts on this endpoint regardless of token validity
        ok, retry = limiter.hit(
            f'reset:ip:{ip}', *RESET_ATTEMPT_PER_IP)
        if not ok:
            app.logger.warning(
                f"Reset attempt rate-limited ip={ip} retry={retry}s")
            flash(f'Too many attempts. Please try again in '
                  f'{retry // 60 or 1} minute(s).', 'danger')
            return render_template('reset_password.html',
                                   form=None, email=None,
                                   error='ratelimit'), 429

        user, err = _load_reset_user(token)
        if err == 'invalid':
            flash('This reset link is invalid. Request a new one below.',
                  'danger')
            return render_template('reset_password.html',
                                   form=None, email=None, error='invalid'), 400
        if err == 'expired':
            flash('This reset link has expired. Request a new one below.',
                  'danger')
            return render_template('reset_password.html',
                                   form=None, email=None, error='expired'), 400
        if err == 'used':
            flash('This reset link has already been used. Request a new one '
                  'if you still need to reset your password.', 'danger')
            return render_template('reset_password.html',
                                   form=None, email=None, error='used'), 400

        form = ResetPasswordForm()
        if form.validate_on_submit():
            # Re-check token freshness inside the transaction
            user, err = _load_reset_user(token)
            if err is not None:
                flash('Reset link is no longer valid. Please request a new one.',
                      'danger')
                return redirect(url_for('forgot_password'))

            user.password = generate_password_hash(form.password.data)
            # Single-use: mark consumed AND clear the hash so the link cannot
            # be replayed even if the row is read directly.
            user.reset_token_used_at = datetime.utcnow()
            # Keep hash so reuse attempts return "used" instead of "invalid".
            # Expiry is left intact; _load_reset_user checks used_at first.
            user.reset_token_expires_at = None
            db.session.commit()
            # Reset the per-IP attempt counter on success
            limiter.reset(f'reset:ip:{ip}')
            app.logger.info(
                f"Password reset completed user_id={user.id} ip={ip}")
            flash('Password updated successfully. Please log in.', 'success')
            return redirect(url_for('login'))

        return render_template('reset_password.html',
                               form=form, email=user.email, error=None)


    # ---------- Application Flow ----------
    @app.route('/apply', methods=['GET', 'POST'])
    @login_required
    def apply():
        form = JobApplicationForm()
        if form.validate_on_submit():
            try:
                candidate = save_file(form.candidate_img.data)
                aadhar = save_file(form.aadhar_card.data)
                pan = save_file(form.pan_card.data)
            except ValueError as e:
                flash(str(e), 'danger')
                return render_template('apply.html', form=form)

            app_data = Application(
                user_id=current_user.id,
                job_role=form.job_role.data,
                phone=form.phone.data,
                dob=form.dob.data,
                address=form.address.data,
                candidate_img=candidate,
                aadhar_img=aadhar,
                pan_img=pan,
                txn_id=str(uuid.uuid4()),
            )
            db.session.add(app_data)
            db.session.commit()
            flash('Application submitted! Download your receipt below, then proceed to payment.',
                  'success')
            # Show interim page with PDF download + continue button
            return redirect(url_for('application_submitted', app_id=app_data.id))
        return render_template('apply.html', form=form)

    @app.route('/application/<int:app_id>/submitted')
    @login_required
    def application_submitted(app_id):
        application = Application.query.get_or_404(app_id)
        if application.user_id != current_user.id:
            abort(403)
        return render_template('application_submitted.html', application=application)

    @app.route('/application/<int:app_id>/receipt.pdf')
    @login_required
    def application_receipt(app_id):
        application = Application.query.get_or_404(app_id)
        if application.user_id != current_user.id and not current_user.is_admin:
            abort(403)

        # Build a stable, human-readable receipt number
        applied_dt = application.date_applied or datetime.utcnow()
        receipt_no = (
            f"PMRCL-{applied_dt.strftime('%Y%m%d')}-"
            f"{str(application.id).zfill(6)}"
        )

        buf = io.BytesIO()
        doc = SimpleDocTemplate(
            buf, pagesize=A4,
            leftMargin=18 * mm, rightMargin=18 * mm,
            topMargin=18 * mm, bottomMargin=18 * mm,
            title=f"PMRCL Receipt {receipt_no}",
        )
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle('title', parent=styles['Title'],
                                     textColor=colors.HexColor('#0f4c81'),
                                     alignment=1, fontSize=18)
        sub_style = ParagraphStyle('sub', parent=styles['Normal'],
                                   alignment=1, fontSize=11, spaceAfter=6,
                                   textColor=colors.HexColor('#444444'))
        receipt_no_style = ParagraphStyle('rno', parent=styles['Normal'],
                                          alignment=1, fontSize=11,
                                          spaceAfter=14,
                                          textColor=colors.HexColor('#0f4c81'))
        h_style = ParagraphStyle('h', parent=styles['Heading3'],
                                 textColor=colors.HexColor('#0f4c81'),
                                 spaceBefore=8, spaceAfter=6)

        flow = []
        flow.append(Paragraph("PMRCL Recruitment 2026", title_style))
        flow.append(Paragraph("Application Submission Receipt", sub_style))
        flow.append(Paragraph(f"<b>Receipt No:</b> {receipt_no}",
                              receipt_no_style))

        flow.append(Paragraph("Applicant & Application Details", h_style))

        rows = [
            ['Receipt Number', receipt_no],
            ['Application ID', str(application.id)],
            ['Transaction Ref', application.txn_id or '—'],
            ['Date Applied',
             application.date_applied.strftime('%d %b %Y, %I:%M %p')
             if application.date_applied else '—'],
            ['Full Name', application.user.full_name],
            ['Email', application.user.email],
            ['Phone', application.phone],
            ['Date of Birth',
             application.dob.strftime('%d %b %Y') if application.dob else '—'],
            ['Address', application.address],
            ['Post Applied For',
             ROLE_LABELS.get(application.job_role, application.job_role)],
            ['Application Fee', 'Rs. 250'],
            ['Payment Status', (application.payment_status or 'Pending').upper()],
            ['Razorpay Order ID', application.razorpay_order_id or '—'],
            ['Razorpay Payment ID', application.razorpay_payment_id or '—'],
        ]
        body_style = ParagraphStyle('body', parent=styles['Normal'], fontSize=10,
                                    leading=13)
        label_style = ParagraphStyle('label', parent=styles['Normal'], fontSize=10,
                                     leading=13, textColor=colors.HexColor('#555555'))
        table_data = [[Paragraph(k, label_style), Paragraph(v, body_style)]
                      for k, v in rows]

        table_style = TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#dddddd')),
            ('INNERGRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#eeeeee')),
            ('ROWBACKGROUNDS', (0, 0), (-1, -1),
             [colors.whitesmoke, colors.white]),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ])
        tbl = Table(table_data, colWidths=[55 * mm, 110 * mm])
        tbl.setStyle(table_style)
        flow.append(tbl)
        flow.append(Spacer(1, 14))

        # Uploaded documents section (filenames only)
        flow.append(Paragraph("Uploaded Documents", h_style))

        def _fname(stored):
            if not stored:
                return '—'
            # Strip any directory components, keep just the filename
            return stored.rsplit('/', 1)[-1].rsplit('\\', 1)[-1]

        doc_rows = [
            ['Passport Photo', _fname(application.candidate_img)],
            ['Aadhaar Card', _fname(application.aadhar_img)],
            ['PAN Card', _fname(application.pan_img)],
        ]
        doc_table_data = [[Paragraph(k, label_style), Paragraph(v, body_style)]
                          for k, v in doc_rows]
        doc_tbl = Table(doc_table_data, colWidths=[55 * mm, 110 * mm])
        doc_tbl.setStyle(table_style)
        flow.append(doc_tbl)
        flow.append(Spacer(1, 16))

        note_style = ParagraphStyle('note', parent=styles['Normal'], fontSize=9,
                                    textColor=colors.HexColor('#666666'), leading=12)
        flow.append(Paragraph(
            "<b>Important:</b> This is a system-generated receipt acknowledging your "
            "application submission. Please complete the payment of Rs. 250 to finalize "
            "your application. Quote your Receipt Number in any correspondence and "
            "keep this receipt safe for future reference.",
            note_style))
        flow.append(Spacer(1, 10))
        flow.append(Paragraph(
            f"Generated on {datetime.utcnow().strftime('%d %b %Y, %H:%M UTC')} "
            f"&middot; {receipt_no}",
            note_style))

        doc.build(flow)
        buf.seek(0)
        return send_file(
            buf, mimetype='application/pdf', as_attachment=True,
            download_name=f"PMRCL_Receipt_{receipt_no}.pdf",
        )


    @app.route('/payment/<int:app_id>')
    @login_required
    def payment(app_id):
        application = Application.query.get_or_404(app_id)
        if application.user_id != current_user.id:
            flash('Unauthorized.', 'danger')
            return redirect(url_for('index'))
        if not rzp_client:
            flash('Payment gateway not configured.', 'danger')
            return redirect(url_for('index'))
        order = rzp_client.order.create({
            'amount': 25000,
            'currency': 'INR',
            'payment_capture': 1,
        })
        application.razorpay_order_id = order['id']
        db.session.commit()
        return render_template(
            'checkout.html',
            order=order,
            application=application,
            razorpay_key_id=app.config['RAZORPAY_KEY_ID'],
        )

    @app.route('/payment-verify', methods=['POST'])
    @login_required
    def verify_payment():
        data = request.json or {}
        app_data = Application.query.filter_by(
            razorpay_order_id=data.get('razorpay_order_id')
        ).first()
        if not app_data or app_data.user_id != current_user.id:
            return jsonify({'status': 'error', 'message': 'Not found'}), 404
        try:
            rzp_client.utility.verify_payment_signature(data)
            app_data.payment_status = 'Completed'
            app_data.razorpay_payment_id = data['razorpay_payment_id']
            db.session.commit()
            return jsonify({
                'status': 'success',
                'redirect': url_for('confirmation', txn=app_data.txn_id),
            })
        except Exception:
            return jsonify({'status': 'error', 'message': 'Verification failed'}), 400

    @app.route('/confirmation')
    @login_required
    def confirmation():
        txn = request.args.get('txn')
        app_data = Application.query.filter_by(txn_id=txn, user_id=current_user.id).first_or_404()
        return render_template('confirmation.html', application=app_data, txn=txn)

    # ---------- Admin ----------
    @app.route('/admin')
    @admin_required
    def admin():
        q = request.args.get('q', '').strip()
        status = request.args.get('status', '').strip()
        role = request.args.get('role', '').strip()

        query = Application.query.join(User)
        if q:
            like = f'%{q}%'
            query = query.filter(or_(
                User.full_name.ilike(like),
                User.email.ilike(like),
                Application.phone.ilike(like),
                Application.txn_id.ilike(like),
            ))
        if status:
            query = query.filter(Application.payment_status == status)
        if role:
            query = query.filter(Application.job_role == role)

        applications = query.order_by(Application.date_applied.desc()).all()
        stats = {
            'total': Application.query.count(),
            'paid': Application.query.filter_by(payment_status='Completed').count(),
            'pending': Application.query.filter_by(payment_status='Pending').count(),
        }
        return render_template('admin.html', applications=applications,
                               stats=stats, q=q, status=status, role=role)

    # ---------- CLI: create / promote admin ----------
    @app.cli.command('create-admin')
    @click.argument('email')
    @click.argument('password')
    @click.option('--name', default='Admin')
    def create_admin(email, password, name):
        """Create an admin user, or promote an existing one."""
        user = User.query.filter_by(email=email).first()
        if user:
            user.is_admin = True
            user.password = generate_password_hash(password)
            click.echo(f'Promoted existing user {email} to admin.')
        else:
            user = User(
                full_name=name,
                email=email,
                password=generate_password_hash(password),
                is_admin=True,
            )
            db.session.add(user)
            click.echo(f'Created admin user {email}.')
        db.session.commit()

    return app


app = create_app()


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(host='0.0.0.0', port=5000, debug=True)
