# Gunicorn configuration for speech-to-text app
# This file is loaded by gunicorn when starting the server with: gunicorn -c gunicorn_conf.py app:app
import multiprocessing

bind = '0.0.0.0:8000'
workers = 3
worker_class = 'sync'
# timeout in seconds
timeout = 1200
# graceful timeout
graceful_timeout = 30
loglevel = 'info'
accesslog = '-'  # stdout
errorlog = '-'
