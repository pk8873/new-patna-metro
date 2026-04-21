import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-change-me')
    db_url = os.getenv('DATABASE_URL', 'sqlite:///metro.db')
    if db_url.startswith('postgres://'):
        db_url = db_url.replace('postgres://', 'postgresql://', 1)
    SQLALCHEMY_DATABASE_URI = db_url
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    UPLOAD_FOLDER = os.path.join('static', 'uploads')
    # 10 MB per file (raised from 2MB)
    MAX_PER_FILE_BYTES = 10 * 1024 * 1024
    # Total request size cap = 4 files * 10MB + headroom
    MAX_CONTENT_LENGTH = 50 * 1024 * 1024
    RAZORPAY_KEY_ID = os.getenv('RAZORPAY_KEY_ID', '')
    RAZORPAY_KEY_SECRET = os.getenv('RAZORPAY_KEY_SECRET', '')
