FROM python:3.15-slim

COPY requirements.txt /tmp
RUN pip3 install -r /tmp/requirements.txt

# Playwright's bundled Node driver links against libatomic, which the slim
# base image does not ship; without it every playwright command dies with
# "error while loading shared libraries: libatomic.so.1" (exit 127).
RUN apt-get update && \
    apt-get install -y --no-install-recommends libatomic1 && \
    rm -rf /var/lib/apt/lists/*

RUN playwright install && \
    playwright install-deps && \
    playwright install chromium
COPY *.py /usr/local/bin/

RUN mkdir /data
VOLUME /data
WORKDIR /data

CMD [ "getcomics_RSS.py" ]

ARG IMAGE_SOURCE
#https://github.com/k8s-at-home/template-container-image
LABEL org.opencontainers.image.source=$IMAGE_SOURCE 
