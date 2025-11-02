FROM python:3.11-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
COPY requirements.txt* pyproject.toml* ./
RUN pip install --no-cache-dir -r requirements.txt ||             (pip install --no-cache-dir build && python -m build && pip install --no-cache-dir .)
COPY . .
EXPOSE 8000
CMD ["python","FIB/bot.py"]