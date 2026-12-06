FROM python:3.12-slim
ENV PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/opt/arena
COPY arena/__init__.py arena/course_config.py arena/course_validation.py arena/course_policy.py arena/guest.py arena/task_guard.py /opt/arena/arena/
USER 65534:65534
ENTRYPOINT ["python","-P","-s","-u","-m","arena.guest","--production-sandbox"]
