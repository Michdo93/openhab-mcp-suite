FROM python:3.13-slim
RUN pip install --no-cache-dir openhab-mcp-suite \
 && useradd --create-home ohmcp && install -d -o ohmcp -m 700 /home/ohmcp/state
USER ohmcp
ENV OHMCP_STATE_DIR=/home/ohmcp/state
VOLUME /home/ohmcp/state
EXPOSE 8765
ENTRYPOINT ["ohmcp"]
CMD ["serve", "--http", "--host", "0.0.0.0", "--allowed-host", "localhost:8765"]
