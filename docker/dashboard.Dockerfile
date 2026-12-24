FROM python:3.12-slim
RUN pip install --no-cache-dir streamlit==1.41.1 deltalake==0.24.0 pandas==2.2.3
