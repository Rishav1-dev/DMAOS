# The auditors' container: Python and one tool. The project's code is mounted read-only at /code. Built by compose.yaml.
ARG BASE=python:3.12-slim
FROM ${BASE}
USER root
WORKDIR /
COPY --chmod=0755 audit/auditor.py board_audit_code.py /opt/audit/
RUN mkdir -m 1777 /reports
ENTRYPOINT []
CMD ["sleep", "infinity"]
