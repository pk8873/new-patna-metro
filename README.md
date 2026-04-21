# Patna Metro Recruitment Portal (Flask)

## Local setup
```bash
python -m venv .venv
source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env          # edit values
python app.py
```
Visit http://localhost:5000

## Deploy (Render / Railway / Heroku)
1. Push to GitHub.
2. Create a web service.
3. Set env vars: SECRET_KEY, DATABASE_URL, RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET.
4. Build: `pip install -r requirements.txt`
5. Start: `gunicorn app:app`

## Templates
Place your HTML templates (base.html, index.html, blog.html, login.html,
register.html, apply.html, checkout.html, confirmation.html) inside `templates/`
and your CSS inside `static/css/style.css`.
