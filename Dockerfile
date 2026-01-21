FROM node:20-alpine

# Install Python (Alpine 3.20+ provides Python 3.12 as python3 package)
USER root
RUN apk add --no-cache python3 py3-pip su-exec

# Optional (nice for Angular workflows)
RUN npm install -g @angular/cli

WORKDIR /workspace

COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["sh", "-lc", "tail -f /dev/null"]