FROM python:3.12-slim
ENV PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1
COPY arena/guest.py /guest.py
USER 65534:65534
ENTRYPOINT ["python","-P","-u","/guest.py"]
