"""Desktop setup must only hand reviewed arguments to an interactive terminal."""

import os
from pathlib import Path
import shlex
import subprocess
import sys
from unittest.mock import Mock

import pytest

from lx_administration import gui


@pytest.mark.parametrize("task", gui.TASKS, ids=lambda task: task.title)
def test_remote_task(task):
    path = "/home/user/Lux Nix's checkout"
    profile = "/data/profile $(uname); a.yml"
    value = {gui.PROFILE: profile, gui.HOST: "demo-01", gui.RECOVERY_DEVICE: "", "": ""}[task.field]
    args = gui.command(task, path, "admin@demo", value)
    assert args[:-1] == ["ssh", "-tt", "-o", "StrictHostKeyChecking=yes", "--", "admin@demo"]
    assert shlex.split(args[-1]) == [
        "cd",
        path,
        "&&",
        "exec",
        "devenv",
        "shell",
        "luxnix",
        *task.args,
        *([value] if value else []),
    ]
    assert "--apply" not in args[-1]


@pytest.mark.parametrize("remote", ["-oProxyCommand=x", "user@-host", "user@host:22", "a;id", "a\nb", "host name"])
def test_invalid_destination(remote):
    with pytest.raises(ValueError):
        gui.command(gui.TASKS[0], "/repo", remote, "")


def test_local_checkout_and_profile(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    task = next(t for t in gui.TASKS if "--profile" in t.args)
    profile = tmp_path / "my host.yml"
    with pytest.raises(ValueError, match="checkout"):
        gui.command(task, str(tmp_path), "", str(profile))
    (tmp_path / "devenv.nix").touch()
    (tmp_path / "lx_administration").mkdir()
    (tmp_path / "lx_administration/cli.py").touch()
    with pytest.raises(ValueError, match="profile"):
        gui.command(task, str(tmp_path), "", str(profile))
    profile.touch()
    assert gui.command(task, str(tmp_path), "", str(profile)) == [
        "devenv",
        "shell",
        "luxnix",
        "install",
        "--profile",
        str(profile),
    ]


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_terminal(monkeypatch, platform):
    args = gui.command(gui.TASKS[0], "/repo with spaces", "user@server", "")
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(gui.shutil, "which", lambda name: "/bin/" + name)
    monkeypatch.setattr(gui.subprocess, "CREATE_NEW_CONSOLE", 16, raising=False)
    spawn = Mock()
    spawn.return_value.returncode = 0
    if platform == "linux":

        def accept(cmd, **kwargs):
            ticket = Path(cmd[cmd.index(gui._LINUX_RUN) + 1])
            ticket.rename(ticket.with_suffix(".ready"))

        spawn.side_effect = accept
    monkeypatch.setattr(gui.subprocess, "Popen", spawn)
    monkeypatch.setattr(gui.subprocess, "run", spawn)
    gui.launch(args, "/repo with spaces")
    spawn.assert_called_once()
    cmd = spawn.call_args.args[0]
    if platform == "darwin":
        assert cmd[0] == "/usr/bin/osascript"
        assert shlex.split(cmd[-1]) == ["/bin/ssh", *args[1:]]
    else:
        assert cmd[-len(args) :] == ["/bin/ssh", *args[1:]]
        if platform == "win32":
            assert spawn.call_args.kwargs["creationflags"] == 16
        else:
            assert cmd[:2] == ["/bin/x-terminal-emulator", "-e"]
    if platform != "linux":
        with pytest.raises(ValueError, match="Linux"):
            gui.command(gui.TASKS[0], "/repo", "", "")


def test_review_and_launch(monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Needs a graphical display")
    monkeypatch.setattr(tk, "Tk", lambda: root)
    monkeypatch.setattr(root, "mainloop", lambda: None)
    launch = Mock()
    monkeypatch.setattr(gui, "launch", launch)
    monkeypatch.setattr(sys, "platform", "darwin")

    def widgets(parent):
        for child in parent.winfo_children():
            yield child
            yield from widgets(child)

    def click(text):
        next(w for w in widgets(root) if "text" in w.keys() and w.cget("text") == text).invoke()

    try:
        gui.main()
        click("Encrypt in place")
        click("Next  ›")
        assert any(
            w.winfo_class() == "TRadiobutton" and w.cget("text").startswith("Start without backup")
            for w in widgets(root)
        )
        fields = [w for w in widgets(root) if w.winfo_class() == "TEntry"]
        for field, value in zip(fields, ["admin@demo", "/srv/Linux checkout", ""], strict=True):
            field.insert(0, value)
        click("Next  ›")
        click("‹  Back")
        click("Next  ›")
        launch.assert_not_called()
        click("Open terminal")
        for _ in range(50):
            root.update()
            if launch.called:
                break
            root.after(10)
        launch.assert_called_once()
        assert (
            launch.call_args.args[0][-1]
            == "cd '/srv/Linux checkout' && exec devenv shell luxnix wizard encrypt --step status"
        )
    finally:
        root.destroy()


@pytest.mark.parametrize("platform", ["linux", "darwin"])
@pytest.mark.parametrize("missing", [True, False])
def test_browser_fallback(monkeypatch, platform, missing):
    from lx_administration import gui_browser

    monkeypatch.setattr(sys, "platform", platform)
    tk = Mock(TclError=RuntimeError)
    tk.Tk.side_effect = RuntimeError("no display")
    monkeypatch.setitem(sys.modules, "tkinter", None if missing else tk)
    browser = Mock()
    monkeypatch.setattr(gui_browser, "run", browser)
    gui.main()
    browser.assert_called_once_with()


@pytest.fixture
def browser(monkeypatch):
    import gc
    from http.client import HTTPConnection
    from threading import Thread
    from urllib.parse import urlencode

    from lx_administration.gui_browser import Wizard

    # Finalize any Tk variables on the main thread before the HTTP worker starts.
    gc.collect()
    with Wizard() as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()

        def request(action="", origin=server.origin, path=server.path, **fields):
            conn = HTTPConnection(*server.server_address, timeout=5)
            if action:
                headers = {"Content-Type": "application/x-www-form-urlencoded", "Origin": origin}
                conn.request("POST", path, urlencode(dict(action=action, **fields)), headers)
            else:
                conn.request("GET", path)
            response = conn.getresponse()
            body = response.read().decode()
            conn.close()
            return response.status, body

        launch = Mock()
        monkeypatch.setattr(gui, "launch", launch)
        try:
            yield server, request, launch
        finally:
            server.shutdown()
            thread.join()


def test_browser_review(browser):
    import re

    server, request, launch = browser
    assert request(path="/")[0] == 404
    page = request()[1]
    assert gui.TASKS[0].args == ("setup",)
    assert page.index("Choose root encryption workflow") < page.index("Install a new machine")
    assert "LX-Annotate requires verified LUKS2 root encryption" in page
    assert "Encrypt in place" in page
    index = next(i for i, t in enumerate(gui.TASKS) if t.args == ("wizard", "encrypt"))
    destination = request("destination", task=index)[1]
    assert "SSH destination" in destination and "start locally on Linux" in destination
    assert request("review", origin="https://example.com", task=index)[0] == 403
    assert request("launch", review="missing")[0] == 409
    args = dict(task=index, remote="user@demo", checkout="/repo <example>")
    assert "&lt;example&gt;" in request("review", **args)[1]
    assert request("back")[0] == 200 and server.pending is None
    status, page = request("review", **args)
    assert status == 200 and "Open terminal" in page
    token = re.search(r'name="review" value="([^"]+)"', page)[1]
    launch.assert_not_called()
    assert request("launch", review="stale")[0] == 409
    assert request("shortcut", review=token)[0] == 409
    assert request("unknown")[0] == 400
    assert request("launch", review=token, checkout="/other")[0] == 200
    assert server.done and request("launch", review=token)[0] == 409
    launch.assert_called_once()
    assert (
        launch.call_args.args[0][-1] == "cd '/repo <example>' && exec devenv shell luxnix wizard encrypt --step status"
    )
    assert launch.call_args.args[1] == args["checkout"]


def test_browser_requires_linux_destination_on_mac(monkeypatch, browser):
    server, request, launch = browser
    monkeypatch.setattr(sys, "platform", "darwin")
    assert "Enter the SSH destination" in request("review", task=0, checkout="/repo")[1]
    assert request("cancel")[0] == 200
    assert server.done
    launch.assert_not_called()


def admin_index(action):
    return next(i for i, option in enumerate(gui.OPTIONS) if option.action == action)


def test_browser_share_is_offline_and_bound_to_review(browser):
    import re

    server, request, launch = browser
    task = admin_index("share")
    status, form = request("destination", task=task)
    assert status == 200 and 'name="checkout"' not in form and 'name="remote"' not in form
    status, page = request("review", task=task, value="center_a", value1="https://review.center.example")
    assert status == 200 and "Save instructions" in page and "Open terminal" not in page
    token = re.search(r'name="review" value="([^"]+)"', page)[1]
    result = request("shortcut", review=token, value1="https://other.example")
    assert result == (200, "[InternetShortcut]\r\nURL=https://review.center.example/\r\n")
    assert "center_a" in request("instructions", review=token)[1]
    assert "Share review finished" in request("cancel")[1] and server.done
    launch.assert_not_called()


def test_browser_asset_review_binds_all_fields(browser):
    import re

    _, request, launch = browser
    task = admin_index("pin")
    values = ["/staged/net.pt", "demo", "1.1", "demo model", "label set", "0"]
    data = {"value" + (str(i) if i else ""): v for i, v in enumerate(values)}
    status, page = request("review", task=task, checkout="/repo", remote="admin@target", **data)
    assert status == 200 and "nix run" in page
    token = re.search(r'name="review" value="([^"]+)"', page)[1]
    launch.assert_not_called()
    request("launch", review=token, task=admin_index("apply"))
    assert shlex.split(launch.call_args.args[0][-1]) == [
        "cd",
        "/repo",
        "&&",
        "exec",
        "nix",
        "run",
        ".#lux-assets",
        "--",
        "pin",
        *values,
    ]


def test_browser_asset_apply_requires_review(browser):
    _, request, launch = browser
    assert request("launch")[0] == 409
    status, page = request("review", task=admin_index("apply"), remote="user@target")
    assert status == 200 and "exec lux-assets apply" in page and "Apply all deployed assets" in page
    assert "packages and vocabulary" in page
    assert request("cancel")[0] == 200
    launch.assert_not_called()


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_dashboard_stays_on_controller(monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    task = gui.OPTIONS[admin_index("dashboard")]
    path = str(Path(__file__).resolve().parents[1])
    plan = gui.review(task, path, "", ["operator", "demo-01,demo-02"])
    assert plan.args[-4:] == ["--user", "operator", "demo-01", "demo-02"]
    assert plan.summary.startswith("cd " + shlex.quote(path))
    with pytest.raises(ValueError, match="local controller"):
        gui.review(task, path, "admin@other", ["operator", "demo-01"])
    if platform == "darwin":
        monkeypatch.setattr(gui.shutil, "which", lambda command: "/bin/" + command)
        run = Mock(return_value=Mock(returncode=0))
        monkeypatch.setattr(gui.subprocess, "run", run)
        gui.launch(plan.args, plan.checkout)
        assert shlex.split(run.call_args.args[0][-1])[:4] == ["cd", path, "&&", "/bin/uv"]


@pytest.mark.parametrize(
    "action, command",
    [
        ("hub-export", ["lx-annotate-tunnel", "gc-09", "--hub-export"]),
        ("hub-status", ["vault-site-preflight", "gc-09", "--status"]),
        ("hub-enroll", ["enroll-reachable-hub-sites", "--site", "gc-09", "--ask-sudo-password"]),
        ("offload", ["lx-annotate-monitor", "--offload", "--user", "operator", "gc-09"]),
    ],
)
def test_transfer_review_uses_one_site_and_an_interactive_terminal(monkeypatch, action, command):
    monkeypatch.setattr(sys, "platform", "linux")
    task = gui.OPTIONS[admin_index(action)]
    path = str(Path(__file__).resolve().parents[1])
    login = ["operator"] if action == "offload" else []
    plan = gui.review(task, path, "", [*login, "gc-09"])
    assert plan.args == ["devenv", "shell", *command]
    assert not plan.inline and plan.resume is None
    for invalid in ("", "gc-09,gc-10", "--help", "--dry-run", "x --other", "gc-09;id"):
        with pytest.raises(ValueError):
            gui.review(task, path, "", [*login, invalid])
    if task.ssh:
        remote = gui.review(task, "/repo", "admin@controller", ["gc-09"])
        assert shlex.split(remote.args[-1]) == ["cd", "/repo", "&&", "exec", *plan.args]
    else:
        with pytest.raises(ValueError, match="local controller"):
            gui.review(task, path, "admin@controller", [*login, "gc-09"])


def test_offload_requires_a_personal_login_on_the_mac_controller(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    task = gui.OPTIONS[admin_index("offload")]
    path = str(Path(__file__).resolve().parents[1])
    for login in ("", " ", "root", "endoreg-service-user"):
        with pytest.raises(ValueError, match="personal"):
            gui.review(task, path, "", [login, "gc-09"])
    assert gui.review(task, path, "", ["operator", "gc-09"]).args == [
        "uv", "run", "--frozen", "--extra", "controller", "python", "scripts/lx-annotate-monitor.py",
        "--offload", "--user", "operator", "gc-09",
    ]


def test_admin_transport_and_tunnel(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    path = str(Path(__file__).resolve().parents[1])
    tunnel = gui.OPTIONS[admin_index("tunnel")]
    assert gui.review(tunnel, path, "", ["demo-01"]).args == ["devenv", "shell", "lx-annotate-tunnel", "demo-01"]
    with pytest.raises(ValueError):
        gui.review(tunnel, path, "", ["--help"])
    connectivity = gui.OPTIONS[admin_index("connectivity")]
    assert gui.review(connectivity, "/repo", "operator@control", ["demo"]).args[-1] == (
        "cd /repo && exec devenv shell check-connectivity demo"
    )
    status = gui.OPTIONS[admin_index("status")]
    assert gui.review(status, "/irrelevant", "", []).summary == "lux-assets status"


@pytest.mark.skipif(sys.platform != "linux", reason="Linux pseudo-terminal")
def test_linux_encryption_terminal(monkeypatch, tmp_path):
    import pty

    monkeypatch.setenv("LD_LIBRARY_PATH", str(tmp_path))
    monkeypatch.setattr(gui, "_TERMINALS", (("broken", "-e"), ("konsole", "--separate", "-e")))
    monkeypatch.setattr(gui.shutil, "which", lambda name: name)
    spawn = subprocess.Popen
    children = []
    master, slave = pty.openpty()

    def terminal(cmd, **kwargs):
        assert "LD_LIBRARY_PATH" not in kwargs["env"]
        if cmd[0] == "broken":
            raise OSError("unavailable")
        assert cmd[:3] == ["konsole", "--separate", "-e"]
        child = spawn(cmd[3:], stdin=slave, stdout=slave, stderr=slave, **kwargs)
        children.append(child)
        return child

    monkeypatch.setattr(gui.subprocess, "Popen", terminal)
    probe = "import pathlib,sys; assert sys.argv[1:]==['wizard','encrypt']; pathlib.Path('result').write_text(input())"
    try:
        gui.launch([sys.executable, "-I", "-c", probe, "wizard", "encrypt"], str(tmp_path))
        assert os.environ["LD_LIBRARY_PATH"] == str(tmp_path)
        os.write(master, b"interactive\n")
        os.write(master, b"\n")
        assert children[0].wait(timeout=5) == 0
        assert (tmp_path / "result").read_text() == "interactive"
    finally:
        os.close(slave)
        os.close(master)
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait()


def test_detached_or_failed_terminal_cannot_launch_late(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(gui, "_START_TIMEOUT", 0)
    monkeypatch.setattr(gui, "_TERMINALS", (("konsole", "-e"), ("xterm", "-e")))
    monkeypatch.setattr(gui.shutil, "which", lambda name: name)
    process = Mock()
    process.poll.side_effect = [1, 0]
    spawn = Mock(return_value=process)
    monkeypatch.setattr(gui.subprocess, "Popen", spawn)
    with pytest.raises(OSError, match=r"konsole .*exit 1.*xterm .*no interactive terminal"):
        gui.launch(["devenv", "shell", "luxnix", "wizard", "encrypt"], "/repo")
    tickets = [cmd[cmd.index(gui._LINUX_RUN) + 1] for (cmd,), _ in spawn.call_args_list]
    assert len(tickets) == 2 and tickets[0] == tickets[1]
    assert not Path(tickets[0]).exists()


def test_browser_terminal_failure_requires_fresh_review(browser):
    import re

    server, request, launch = browser
    launch.side_effect = OSError("No interactive terminal")
    index = next(i for i, t in enumerate(gui.OPTIONS) if t.title == "Encrypt in place")
    _, review = request("review", task=index, remote="user@demo", checkout="/repo")
    token = re.search(r'name="review" value="([^"]+)"', review)[1]
    result = request("launch", review=token)[1]
    assert "Could not launch" in result and "No interactive terminal" in result
    assert not server.done and request("launch", review=token)[0] == 409
    launch.assert_called_once()


def test_browser_encryption_options(browser):
    _, request, launch = browser
    task = admin_index("encrypt")
    args = dict(task=task, checkout="/repo", remote="operator@demo")
    destination = request("destination", **args)[1]
    assert "Show saved progress" in destination
    assert 'value="start-no-backup"' in destination and "Start without backup" in destination
    assert "only for either start option or resume" in request("review", step="verify", ram="yes", **args)[1]
    page = request("review", step="start", ram="yes", **args)[1]
    assert "--step start --launch-ram" in page and "Start with backup" in page
    assert "--apply" not in page
    assert "Recovery device" in destination
    assert 'name="value" value="" required' not in destination
    assert "Leave it empty" in request("review", step="status", value="/dev/sdb1", **args)[1]
    page = request("review", step="start-no-backup", ram="yes", value="/dev/sdb1", **args)[1]
    assert "--launch-ram --device /dev/sdb1" in page
    assert "--step start-no-backup --launch-ram" in page and "Start without backup" in page
    assert "--backup" not in page and "--apply" not in page
    assert "Prepare recovery USB" in destination
    assert "whole USB" in request("review", step="format-usb", value="/dev/sdb1", **args)[1]
    page = request("review", step="format-usb", value="/dev/disk/by-id/usb-Test-0:0", **args)[1]
    assert "--step format-usb --device /dev/disk/by-id/usb-Test-0:0" in page
    assert "Erase a disposable USB" in page and "--apply" not in page
    launch.assert_not_called()


def test_browser_model_picker_preserves_metadata(browser, monkeypatch):
    _, request, launch = browser
    task = admin_index("pin")
    args = dict(task=task, checkout="/repo", remote="operator@demo", value1="demo", value2="2")
    assert "Browse weights" in request("destination", **args)[1]
    listing = gui.gui_models.Listing(Path("/staged files"), ["incoming"], ["demo.safetensors"])
    browse = Mock(return_value=listing)
    monkeypatch.setattr(gui, "browse_weights", browse)
    status, page = request("browse:/staged files", **args)
    assert status == 200 and 'value="select:/staged files/demo.safetensors"' in page
    assert 'value="browse:/staged files/incoming"' in page
    browse.assert_called_once_with("/repo", "operator@demo", "/staged files")
    form = request("select:/staged files/demo.safetensors", **args)[1]
    assert 'value="/staged files/demo.safetensors"' in form
    assert 'name="value1" value="demo"' in form
    assert request("browse:", task=admin_index("apply"))[0] == 400
    launch.assert_not_called()


def test_remote_browse_uses_selected_host_and_fixed_helper(monkeypatch):
    reply = '{"Directory":"/path with spaces","Folders":[],"Files":["weights.pt"]}'
    run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout=reply))
    monkeypatch.setattr(gui.subprocess, "run", run)
    assert gui.browse_weights("/repo", "user@demo", "/path with spaces").files == ["weights.pt"]
    cmd = run.call_args.args[0]
    assert cmd[:2] == ["ssh", "-T"] and "StrictHostKeyChecking=yes" in cmd and "BatchMode=yes" in cmd
    assert cmd[-2] == "user@demo"
    assert shlex.split(cmd[-1]) == [
        "cd",
        "/repo",
        "&&",
        "exec",
        "nix",
        "run",
        ".#lux-assets",
        "--",
        "browse-weights",
        "/path with spaces",
    ]
    assert run.call_args.kwargs["stdin"] == subprocess.DEVNULL
    run.side_effect = subprocess.TimeoutExpired(cmd, 60)
    with pytest.raises(ValueError, match="SSH"):
        gui.browse_weights("/repo", "user@demo")


@pytest.mark.parametrize("step", list(gui.STEPS))
def test_encryption_report_is_read_only(browser, monkeypatch, step):
    import re

    server, request, launch = browser
    result = Mock(return_value="test <status>")
    monkeypatch.setattr(gui, "_capture", result)
    _, page = request("review", task=admin_index("encrypt"), step=step, remote="operator@demo", checkout="/repo")
    token = re.search(r'name="review" value="([^"]+)"', page)[1]
    result.assert_not_called()
    code, body = request("report", review=token, step="start")
    if step in {"status", "verify"}:
        assert code == 200 and "test &lt;status&gt;" in body
        assert result.call_args.args[0][-1].endswith("--step " + step)
        assert server.done
    else:
        assert code == 409 and "Show result here" not in page
        result.assert_not_called()
    launch.assert_not_called()


def test_browser_inline_failure_keeps_terminal_option(browser, monkeypatch):
    import re

    _, request, launch = browser
    monkeypatch.setattr(gui, "_capture", Mock(side_effect=OSError("private diagnostics")))
    _, page = request("review", task=admin_index("digest"), value="/demo.pt", remote="admin@demo", checkout="/repo")
    token = re.search(r'name="review" value="([^"]+)"', page)[1]
    _, error = request("report", review=token)
    assert "Open terminal" in error and "private diagnostics" not in error
    assert request("launch", review=token)[0] == 200
    launch.assert_called_once()


def test_installation_status_is_inline_and_build_is_terminal_only():
    task = gui.OPTIONS[admin_index("install-status")]
    status = gui.review(task, "/repo", "admin@controller", ["demo"])
    assert status.inline and status.args[-1].endswith("wizard continue --status demo")
    image = next(t for t in gui.TASKS if "--iso" in t.args)
    build = gui.review(image, "/repo", "admin@controller", ["/media/demo.yml"])
    assert not build.inline and build.args[-1].endswith("install --iso --profile /media/demo.yml")


def test_browser_progress_continues_only_the_reviewed_host(browser, monkeypatch):
    import re

    server, request, launch = browser
    monkeypatch.setattr(gui, "_capture", Mock(return_value="Next <step>"))
    _, page = request("review", task=admin_index("install-status"), checkout="/repo", remote="admin@hub", value="demo")
    first = re.search(r'name="review" value="([^"]+)"', page)[1]
    code, progress = request("report", review=first, value="other")
    assert code == 200 and "Next &lt;step&gt;" in progress and "Continue preparation" in progress
    assert not server.done
    launch.assert_not_called()
    second = re.search(r'name="review" value="([^"]+)"', progress)[1]
    assert first != second
    assert request("launch", review=second, remote="other", checkout="/other", value="other")[0] == 200
    launch.assert_called_once()
    args, checkout = launch.call_args.args
    assert checkout == "/repo"
    assert args[-2:] == ["admin@hub", "cd /repo && exec devenv shell luxnix wizard continue demo"]
    assert request("launch", review=second)[0] == 409


def test_console_exit_starts_on_a_new_line():
    output = subprocess.check_output(
        [sys.executable, "-c", gui._RUN, "", sys.executable, "-c", "print('done')"], input="\n", text=True
    )
    assert output.startswith("done\n\nLuxNix exited with code 0\n")
