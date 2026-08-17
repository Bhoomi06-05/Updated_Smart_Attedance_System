import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Secret key for Flask sessions
SECRET_KEY = os.environ.get('SECRET_KEY', 'ias-secret-key-2026-change-in-production')

# Database configuration
DB_HOST = os.environ.get('DB_HOST', '127.0.0.1')
DB_PORT = int(os.environ.get('DB_PORT', 3306))
DB_USER = os.environ.get('DB_USER', 'root')
DB_PASSWORD = os.environ.get('DB_PASSWORD', 'bhoomi@060605')
DB_NAME = os.environ.get('DB_NAME', 'smart_attendance')

# Face recognition paths
FACE_MODELS_DIR = os.path.join(BASE_DIR, 'static', 'face_models')
KNOWN_FACES_DIR = os.path.join(BASE_DIR, 'static', 'known_faces')
HAAR_CASCADE_PATH = os.path.join(BASE_DIR, 'static', 'haarcascade_frontalface_default.xml')

# LBPH confidence threshold (lower = closer match; reject if above 80)
FACE_CONFIDENCE_THRESHOLD = 80

# Number of face samples to capture per student
FACE_SAMPLE_COUNT = 50

# Ensure directories exist
os.makedirs(FACE_MODELS_DIR, exist_ok=True)
os.makedirs(KNOWN_FACES_DIR, exist_ok=True)