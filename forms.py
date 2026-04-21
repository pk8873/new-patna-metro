from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileRequired, FileAllowed
from wtforms import (StringField, PasswordField, SubmitField,
                     TextAreaField, SelectField, DateField)
from wtforms.validators import DataRequired, Email, EqualTo, Length, Regexp


class RegistrationForm(FlaskForm):
    full_name = StringField('Full Name', validators=[DataRequired(), Length(min=3, max=100)])
    email = StringField('Email', validators=[DataRequired(), Email()])
    # Strong-password rule removed — only required + matching confirm.
    password = PasswordField('Password', validators=[DataRequired()])
    confirm_password = PasswordField('Confirm Password',
        validators=[DataRequired(), EqualTo('password', message='Passwords must match')])
    submit = SubmitField('Register')


class LoginForm(FlaskForm):
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired()])
    submit = SubmitField('Login')


class ForgotPasswordForm(FlaskForm):
    email = StringField('Email', validators=[DataRequired(), Email()])
    submit = SubmitField('Send Reset Link')


class ResetPasswordForm(FlaskForm):
    password = PasswordField('New Password', validators=[DataRequired()])
    confirm_password = PasswordField('Confirm Password',
        validators=[DataRequired(), EqualTo('password', message='Passwords must match')])
    submit = SubmitField('Update Password')


class JobApplicationForm(FlaskForm):
    job_role = SelectField('Job', choices=[
        ('supervisor', 'Supervisor'),
        ('maintenance', 'Maintenance Technician'),
        ('ticket_checker', 'Ticket Checker'),
    ], validators=[DataRequired()])
    phone = StringField('Phone', validators=[
        DataRequired(),
        Regexp(r'^\d{10}$', message='Phone must be 10 digits')
    ])
    dob = DateField('Date of Birth', format='%Y-%m-%d', validators=[DataRequired()])
    address = TextAreaField('Address', validators=[DataRequired()])
    image_types = ['jpg', 'jpeg', 'png', 'pdf']
    candidate_img = FileField('Photo (max 10MB)', validators=[
        FileRequired(), FileAllowed(image_types, 'Images/PDF only!')])
    aadhar_card = FileField('Aadhaar (max 10MB)', validators=[
        FileRequired(), FileAllowed(image_types, 'Images/PDF only!')])
    pan_card = FileField('PAN (max 10MB)', validators=[
        FileRequired(), FileAllowed(image_types, 'Images/PDF only!')])
    submit = SubmitField('Submit Application')
