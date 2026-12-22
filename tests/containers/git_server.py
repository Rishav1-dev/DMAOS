"""A stand-in for GitHub: https, one repository, only the right token gets in. Tests only."""
import base64
import http.server
import os
import ssl
import subprocess
import sys

REPO, CA, TOKEN = "/far/owner/repo.git", "/ca", os.environ["TEST_TOKEN"]
if not os.path.isdir(REPO):
    subprocess.check_call(["git", "init", "-q", "--bare", "-b", "main", REPO])
    subprocess.check_call(["git", "-C", REPO, "config", "http.receivepack", "true"])
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
    tree = subprocess.check_output(["git", "-C", REPO, "mktree"], input=b"")
    blob = subprocess.check_output(["git", "-C", REPO, "hash-object", "-w", "--stdin"], input=b"# demo\n").decode().strip()
    tree = subprocess.check_output(["git", "-C", REPO, "mktree"], input=("100644 blob %s\tREADME.md\n" % blob).encode()).decode().strip()
    first = subprocess.check_output(["git", "-C", REPO, "commit-tree", tree, "-m", "first"], env=env).decode().strip()
    subprocess.check_call(["git", "-C", REPO, "update-ref", "refs/heads/main", first])
subprocess.check_call(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=git.test",
                       "-addext", "subjectAltName=DNS:git.test", "-keyout", "/tmp/key.pem", "-out", CA + "/ca-certificates.crt"],
                      stderr=subprocess.DEVNULL)


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def serve(self):
        want = "Basic " + base64.b64encode(("x-access-token:" + TOKEN).encode()).decode()
        length = int(self.headers.get("Content-Length") or 0)
        if self.headers.get("Transfer-Encoding") == "chunked":
            body = b""
            while True:
                n = int(self.rfile.readline().strip(), 16)
                body += self.rfile.read(n)
                self.rfile.readline()
                if not n:
                    break
        else:
            body = self.rfile.read(length)
        if self.headers.get("Authorization") != want:
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="git"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        path, _, query = self.path.partition("?")
        env = {"PATH": os.environ["PATH"], "GIT_PROJECT_ROOT": "/far", "GIT_HTTP_EXPORT_ALL": "1", "REMOTE_USER": "owner",
               "PATH_INFO": path, "QUERY_STRING": query, "REQUEST_METHOD": self.command, "CONTENT_LENGTH": str(len(body)),
               "CONTENT_TYPE": self.headers.get("Content-Type", ""), "HTTP_CONTENT_ENCODING": self.headers.get("Content-Encoding", ""),
               "GIT_PROTOCOL": self.headers.get("Git-Protocol", "")}
        out = subprocess.run(["git", "http-backend"], input=body, env=env, stdout=subprocess.PIPE).stdout
        head, _, data = out.partition(b"\r\n\r\n")
        lines = [x.split(": ", 1) for x in head.decode().split("\r\n") if ": " in x]
        code = next((int(v.split()[0]) for k, v in lines if k == "Status"), 200)
        self.send_response(code)
        for k, v in lines:
            if k != "Status":
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        print(self.command, self.path, code, flush=True)

    do_GET = do_POST = serve


srv = http.server.ThreadingHTTPServer(("0.0.0.0", 443), H)
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain(CA + "/ca-certificates.crt", "/tmp/key.pem")
srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
print("ready", flush=True)
srv.serve_forever()
