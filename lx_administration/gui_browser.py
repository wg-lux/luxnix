"""One local, short-lived desktop wizard for Python builds without Tk."""

from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import secrets
import sys
from threading import Thread
import time
from urllib.parse import parse_qs
import webbrowser

from lx_administration import gui


STYLE = """
*{box-sizing:border-box}body{margin:0;background:#eff4fa;color:#172c48;font:16px/1.45 system-ui}
main{max-width:840px;margin:4vh auto;background:white;border-radius:12px;
box-shadow:0 10px 36px #1939571a}header{border-radius:12px 12px 0 0;background:#143967;color:white;padding:18px 30px}
header span{float:right}form{padding:24px 30px}h1{font-size:23px;margin:0 0 16px}
h2{font-size:17px;margin:20px 0 8px;scroll-margin-top:12px}
nav{display:flex;flex-wrap:wrap;gap:6px}a{color:#143967;background:#edf2f7;border-radius:6px;
padding:6px 12px;font-size:14px;text-decoration:none}a:hover{background:#dae6f5}
section{display:grid;grid-template-columns:repeat(auto-fit,minmax(265px,1fr));gap:8px}
section label:has(input){margin:0}label{display:block;margin:10px 0}
label:has(input[type=radio]){padding:10px;border:1px solid #ccd9e7;
border-radius:8px;cursor:pointer}label:has(input:checked){background:#edf6ff;border-color:#155baa}
small{display:block;margin-left:26px;color:#425675}input[type=text],pre{width:100%;padding:10px;
border:1px solid #b7c8da;border-radius:6px;white-space:pre-wrap;overflow-wrap:anywhere;font-size:15px}
footer{display:flex;justify-content:flex-end;gap:10px;margin-top:20px;flex-wrap:wrap;
position:sticky;bottom:0;background:white;padding:12px 0;border-top:1px solid #dfe7ef}
button{border:0;border-radius:6px;padding:10px 20px;cursor:pointer;font:inherit;background:#edf2f7}
.picker{max-height:42vh;overflow:auto;display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:5px}
.picker button{text-align:left;overflow-wrap:anywhere}.picker button:hover{background:#d9ebff}
footer button:first-child{order:1;background:#155baa;color:white}strong{color:#a02519}
"""


class Wizard(HTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.path = "/" + secrets.token_urlsafe(32)
        self.pending: tuple[str, gui.Review] | None = None
        self.done = False
        self.timeout = 1

    def get_request(self):
        # Bound idle connections opened speculatively by browsers.
        sock, addr = super().get_request()
        sock.settimeout(3)
        return sock, addr


class Handler(BaseHTTPRequestHandler):
    server: Wizard

    def log_message(self, *args):
        pass  # Keep the private session URL out of access logs.

    def valid(self):
        return self.path == self.server.path and "http://" + self.headers.get("Host", "") == self.server.origin

    def page(self, title, body, step=0, action="", label="Next"):
        buttons = ""
        if action:
            previous = "destination" if step == 3 else "back"
            back = f'<button name="action" value="{previous}" formnovalidate>Back</button>' if step > 1 else ""
            share = action == "shortcut"
            instructions = '<button name="action" value="instructions">Save instructions</button>' if share else ""
            buttons = f"""<footer><button name="action" value="{action}">{label}</button>{instructions}
                <button name="action" value="cancel" formnovalidate>{"Finish" if share else "Cancel"}</button>
                {back}</footer>"""
        status = f"Step {step} of 3" if step else "Setup"
        html = f"""<!doctype html><html lang="en"><meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>LuxNix Setup and Administration</title><style>{STYLE}</style><main><header><span>{status}</span>
            <b>LuxNix</b> &nbsp; / &nbsp; Administration</header><form method="post" autocomplete="off">
            <h1>{title}</h1>{body}{buttons}</form></main></html>""".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; "
            "frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
        )
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        self.wfile.write(html)

    def do_GET(self):
        if not self.valid():
            return self.send_error(404)
        links = "".join(f'<a href="#group{i}">{name}</a>' for i, name in enumerate(gui.GROUPS))
        choices = f"<nav>{links}</nav>"
        for i, (name, group) in enumerate(gui.GROUPS.items()):
            cards = "".join(
                f'<label><input type="radio" name="task" value="{gui.OPTIONS.index(task)}" required> '
                f"<b>{escape(task.title)}</b><small>{escape(task.description)}</small></label>"
                for task in group
            )
            choices += f'<h2 id="group{i}">{name}</h2><section>{cards}</section>'
        self.page("What would you like to do?", choices, 1, "destination")

    def download(self, share, action):
        shortcut = action == "shortcut"
        data = (share.shortcut if shortcut else share.instructions).encode()
        name = "lx-annotate.url" if shortcut else "lx-annotate.txt"
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", f'attachment; filename="{name}"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def picker(self, body, inputs, listing, remote):
        folder = listing.directory
        body += "".join(
            f'<input type="hidden" name="{key}" value="{escape(value)}">' for key, (_, value) in inputs.items()
        )
        body += f"<p>{escape(remote) or 'This computer'}</p><pre>{escape(str(folder))}</pre>"
        body += '<div class="picker">'
        if folder != folder.parent:
            body += f'<button name="action" value="browse:{escape(str(folder.parent))}">↑ Parent folder</button>'
        for kind, names in (("browse", listing.folders), ("select", listing.files)):
            for name in names:
                path = escape(str(folder / name))
                label = escape(name) + ("/" if kind == "browse" else "")
                body += f'<button name="action" value="{kind}:{path}">{label}</button>'
        if not listing.files:
            body += "<p>No supported weights in this folder.</p>"
        body += "</div><p>Choose a folder or a .safetensors, .pt or .pth file. No weights are uploaded.</p>"
        self.page("Browse model weights", body, 2, "destination", "Return to form")

    def do_POST(self):
        if not self.valid() or self.headers.get("Origin") != self.server.origin:
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16384 or self.headers.get_content_type() != "application/x-www-form-urlencoded":
                return self.send_error(400)
            data = parse_qs(self.rfile.read(size).decode(), max_num_fields=16, keep_blank_values=True)
            fields = {key: values[0] for key, values in data.items() if len(values) == 1}
            action = fields["action"]
            pending = self.server.pending
            if action in {"back", "cancel"}:
                self.server.pending = None
            if action == "cancel":
                self.server.done = True
                title = "Share review finished" if pending and pending[1].share else "Setup cancelled"
                return self.page(title, "You can close this tab.")
            if action == "back":
                return self.do_GET()
            if action in {"launch", "instructions", "shortcut", "report"}:
                if not pending or fields.get("review") != pending[0]:
                    return self.send_error(409, "Review the command again")
                plan = pending[1]
                if action == "report" and plan.inline:
                    self.server.pending = None
                    try:
                        result = gui.report(plan)
                    except ValueError as error:
                        self.server.pending = pending
                        body = f"<p>{escape(str(error))}</p><pre>{escape(plan.summary)}</pre>"
                        body += f'<input type="hidden" name="review" value="{pending[0]}">'
                        return self.page("Report unavailable", body, 1, "launch", "Open terminal")
                    if plan.resume:
                        token = secrets.token_urlsafe(24)
                        self.server.pending = (token, plan.resume)
                        body = f"<pre>{escape(result)}</pre><pre>{escape(plan.resume.summary)}</pre>"
                        body += f'<input type="hidden" name="review" value="{token}">'
                        return self.page("Installation progress", body, 1, "launch", plan.resume.button)
                    self.server.done = True
                    return self.page("Result", f"<pre>{escape(result)}</pre>Copy the result before closing this tab.")
                if plan.share and action in {"shortcut", "instructions"}:
                    return self.download(plan.share, action)
                if action != "launch" or plan.share:
                    return self.send_error(409, "Review the selected action again")
                self.server.pending = None
                try:
                    gui.launch(plan.args, plan.checkout)
                except OSError as error:
                    return self.page("Could not launch", escape(str(error)), 1, "back", "Start over")
                self.server.done = True
                return self.page("Continue in the terminal", "You can close this tab. The terminal stays open.")
            index = int(fields["task"])
            if not 0 <= index < len(gui.OPTIONS):
                return self.send_error(400)
            if action not in {"destination", "review"}:
                if gui.OPTIONS[index].action not in {"pin", "digest"} or not action.startswith(("browse:", "select:")):
                    return self.send_error(400)
                if action.startswith("select:"):
                    fields["value"] = action.removeprefix("select:")
        except (ValueError, KeyError):
            return self.send_error(400)

        self.server.pending = None
        task = gui.OPTIONS[index]
        local = sys.platform == "linux" or not task.ssh
        remote = fields.get("remote", "").strip()
        checkout = fields.get("checkout", gui.initial_checkout() if local and task.checkout else "")
        inputs = {}
        if task.ssh:
            hint = " (leave empty for local Linux)" if local else " (user@host)"
            inputs["remote"] = ("SSH destination" + hint, remote)
        if task.checkout:
            inputs["checkout"] = ("Trusted LuxNix checkout", checkout)
        values = []
        for i, label in enumerate(task.fields):
            key = "value" if i == 0 else f"value{i}"
            values.append(fields.get(key, ""))
            inputs[key] = (label, values[-1])
        body = f'<p>{escape(task.description)}</p><input type="hidden" name="task" value="{index}">'
        if action.startswith("browse:"):
            try:
                listing = gui.browse_weights(checkout, remote, action.removeprefix("browse:"))
            except ValueError as error:
                body += f"<strong>{escape(str(error))}</strong>"
            else:
                return self.picker(body, inputs, listing, remote)
        step = fields.get("step", "status")
        ram = fields.get("ram") == "yes"
        if action == "review":
            try:
                plan = gui.review(task, checkout, remote, values, step=step, ram=ram)
            except ValueError as error:
                body += f"<strong>{escape(str(error))}</strong>"
            else:
                token = secrets.token_urlsafe(24)
                self.server.pending = (token, plan)
                if task.action == "encrypt":
                    body += f'<input type="hidden" name="step" value="{escape(step)}">'
                    if ram:
                        body += '<input type="hidden" name="ram" value="yes">'
                if not plan.share:
                    body += f"Run on <b>{escape(remote) or 'this computer'}</b>"
                body += f'<pre>{escape(plan.summary)}</pre><input type="hidden" name="review" value="{token}">'
                body += "".join(
                    f'<input type="hidden" name="{key}" value="{escape(value)}">' for key, (_, value) in inputs.items()
                )
                if plan.share:
                    body += "Save the shortcut and instructions, then choose Finish."
                elif plan.inline:
                    body += (
                        '<button name="action" value="report">Show result here</button>'
                        "<p>Or use the terminal button below for an interactive session.</p>"
                    )
                else:
                    body += "Enter credentials and approvals in the terminal."
                return self.page(escape(task.title), body, 3, "shortcut" if plan.share else "launch", plan.button)
        for key, (label, value) in inputs.items():
            required = "" if (key == "remote" and local) or label == gui.RECOVERY_DEVICE else "required"
            body += f'<label>{escape(label)}<input type="text" name="{key}" value="{escape(value)}" {required}></label>'
            if label == gui.gui_models.WEIGHTS:
                body += (
                    '<button name="action" value="browse:" formnovalidate>Browse weights…</button>'
                    "<small>Runs the Go helper in the selected trusted checkout. "
                    "Select a file on the same host as the command.</small>"
                )
        if task.action == "encrypt":
            for key, (description, _) in gui.STEPS.items():
                checked = "checked" if key == step else ""
                body += (
                    f'<label><input type="radio" name="step" value="{key}" {checked}>'
                    f"<b>{escape(gui.STEP_LABELS.get(key, key.title()))}</b>"
                    f"<small>{escape(description)}</small></label>"
                )
            checked = "checked" if ram else ""
            body += (
                f'<label><input type="checkbox" name="ram" value="yes" {checked}>'
                f"Either start option or resume only. {escape(gui.RAM_HINT)}</label>"
                "<p>Keep a tested independent backup. Verify disks and approve changes in the terminal.</p>"
            )
        if task.ssh:
            body += escape(gui.SSH_HINT)
        self.page(escape(task.title), body, 2, "review", "Review")


def run():
    with Wizard() as server:
        url = server.origin + server.path
        print(f"Open this private setup link on this computer within 15 minutes:\n{url}", flush=True)
        Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        deadline = time.monotonic() + 900
        try:
            while not server.done and time.monotonic() < deadline:
                server.handle_request()
        except KeyboardInterrupt:
            pass
