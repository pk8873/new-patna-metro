release: flask db upgrade
web: gunicorn app:app --workers 3 --threads 2 --timeout 120 --access-logfile - --error-logfile -
