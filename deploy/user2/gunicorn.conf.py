# Single CPU worker; no preload (avoid model/telemetry state across fork).
bind = "0.0.0.0:8080"
workers = 1
worker_class = "sync"
threads = 1
preload_app = False
timeout = 120
graceful_timeout = 30
limit_request_line = 2048
limit_request_fields = 32
limit_request_field_size = 4096
accesslog = None
errorlog = "-"
loglevel = "warning"
forwarded_allow_ips = ""
