"""Review setup and administrator workflows before launching them on the selected machine."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple

from lx_administration import gui_admin as admin, gui_models
from lx_administration.encryption_choices import DEVICE_HINT, LX_ROOT_GUIDANCE, RAM_HINT, RAM_STEPS, STEPS, device_args


class Task(NamedTuple):
    title: str
    description: str
    args: tuple[str, ...]
    field: str = ""
    checkout: bool = True
    ssh: bool = True
    action: str = "setup"

    @property
    def fields(self) -> tuple[str, ...]:
        return (self.field,) if self.field else ()


PROFILE = "Installer profile (.yml)"
HOST = "Inventory hostname"
SSH_HINT = (
    "Use absolute remote paths and a verified SSH host key. For a new machine without a key, "
    "start locally on Linux. See docs/ssh-host-identity.md before connecting."
)
RECOVERY_DEVICE = "Recovery device (--device, optional)"
TASKS = (
    Task("Choose root encryption workflow", LX_ROOT_GUIDANCE, ("setup",)),
    Task("Install a new machine", "Register a machine or resume preparation. Disk erasure is separate.", ("install",)),
    Task("Edit inventory", "Review machine settings and choose services.", ("wizard",)),
    Task("Configure networking", "Plan addresses or configure the installer connection.", ("wizard", "network")),
    Task(
        "Check an installer profile",
        "Validate the YAML without building or accessing disks.",
        ("install", "--check-profile"),
        PROFILE,
    ),
    Task(
        "Build from an existing profile",
        "Build an installer for new or disposable disks. Erasure is a separate step.",
        ("install", "--profile"),
        PROFILE,
    ),
    Task(
        "Encrypt in place",
        DEVICE_HINT,
        ("wizard", "encrypt"),
        RECOVERY_DEVICE,
        action="encrypt",
    ),
    Task(
        "Check installation progress",
        "Show controller evidence and the next step for a registered host. No build or target access.",
        ("wizard", "continue", "--status"),
        HOST,
        action="install-status",
    ),
    Task(
        "Build a bootable installer ISO",
        "Experimental. Build from a reviewed profile on a Linux controller with sufficient memory. No USB writes.",
        ("install", "--iso", "--profile"),
        PROFILE,
    ),
    Task("Inspect encrypted storage", "Check existing mounts and administrator credentials.", ("inspect",), HOST),
)


GROUPS = {
    "Setup": TASKS,
    "Hub transfers": admin.TRANSFERS,
    "Host monitoring": admin.HOSTS,
    "AI models": admin.MODELS,
    "Virtualization shares": admin.SHARES,
}
OPTIONS = tuple(task for group in GROUPS.values() for task in group)


class Review(NamedTuple):
    args: list[str]
    checkout: str
    summary: str
    button: str
    share: admin.Share | None = None
    inline: bool = False
    resume: Review | None = None


STEP_LABELS = {
    "continue": "Continue",
    "check": "Check recovery",
    "start": "Start with backup",
    "start-no-backup": "Start without backup",
    "resume": "Resume guide",
    "format-usb": "Prepare recovery USB",
}


def review(
    task: Task | admin.Admin, checkout: str, remote: str, values: list[str], *, step: str = "status", ram: bool = False
) -> Review:
    if remote and not task.ssh:
        raise ValueError("This operation runs on the local controller.")
    if isinstance(task, Task):
        if task.action == "encrypt":
            if step not in STEPS or (ram and step not in RAM_STEPS):
                raise ValueError("RAM boot is available only for either start option or resume.")
            task = task._replace(args=(*task.args, "--step", step, *(("--launch-ram",) if ram else ())))
        args = command(task, checkout, remote, values[0] if values else "", step=step)
    else:
        built = admin.build(task, values)
        if isinstance(built, admin.Share):
            return Review([], "", built.instructions, "Save shortcut", built)
        checkout = checkout if task.checkout else ""
        args = transport(built, checkout, remote, task.checkout, task.action in {"dashboard", "offload"})
    label = "Apply all deployed assets" if task.action == "apply" else "Open terminal"
    summary = preview(args, checkout)
    if task.action == "encrypt":
        summary = STEPS[step][0] + (" " + RAM_HINT if ram else "") + "\n\n" + summary
        label = STEP_LABELS.get(step, label)
    inline = (
        task.action in {"digest", "pin", "install-status"}
        or (isinstance(task, Task) and "--check-profile" in task.args)
        or (task.action == "encrypt" and step in {"status", "verify"})
    )
    resume = None
    if isinstance(task, Task) and task.action == "install-status":
        continuation = command(task._replace(args=("wizard", "continue")), checkout, remote, values[0])
        description = f"Continue on {remote or 'this computer'}\n{preview(continuation, checkout)}"
        resume = Review(continuation, checkout, description, "Continue preparation")
    return Review(args, checkout, summary, label, inline=inline, resume=resume)


def transport(args: list[str], checkout: str, remote: str, needs_checkout: bool, dashboard: bool = False) -> list[str]:
    if any(not s.isprintable() for s in (checkout, remote)):
        raise ValueError("Remove control characters from the fields.")
    if needs_checkout and not checkout.startswith("/"):
        raise ValueError("Enter the absolute path to the LuxNix checkout.")
    if remote:
        if not re.fullmatch(r"(?:[a-zA-Z0-9_][\w.-]*@)?[a-zA-Z0-9][a-zA-Z0-9.-]*", remote, re.ASCII):
            raise ValueError("Enter an SSH host, alias or user@host. Configure the port in your SSH config.")
        prefix = f"cd {shlex.quote(checkout)} && " if needs_checkout else ""
        return ["ssh", "-tt", "-o", "StrictHostKeyChecking=yes", "--", remote, prefix + "exec " + shlex.join(args)]
    if not sys.platform.startswith("linux") and not (dashboard and sys.platform == "darwin"):
        raise ValueError("Enter the SSH destination of a Linux machine.")
    if needs_checkout:
        required = (
            ("scripts/lx-annotate-monitor.py", "pyproject.toml")
            if dashboard
            else ("devenv.nix", "lx_administration/cli.py")
        )
        if not all((Path(checkout) / f).is_file() for f in required):
            raise ValueError("Select the LuxNix checkout containing " + " and ".join(required) + ".")
    return args


def browse_weights(checkout: str, remote: str, directory: str = "") -> gui_models.Listing:
    if directory and (not directory.startswith("/") or not directory.isprintable()):
        raise ValueError("Choose an absolute directory on the selected Linux host.")
    cmd = [*gui_models.ASSETS, "browse-weights", *([directory] if directory else [])]
    args = transport(cmd, checkout, remote, True)
    try:
        return gui_models.listing(_capture(args, checkout), directory)
    except (OSError, subprocess.SubprocessError, UnicodeError) as error:
        raise ValueError(
            "Cannot browse here. Check directory access, Nix and the updated LuxNix checkout."
            + (" SSH browsing needs a pinned host and noninteractive login." if remote else "")
        ) from error


def _capture(args: list[str], checkout: str) -> str:
    remote = args[0] == "ssh"
    if remote:
        args = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ClearAllForwardings=yes", "-o", "ForwardAgent=no", *args[2:]]
    return subprocess.run(
        args,
        cwd=None if remote else checkout,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    ).stdout


def report(plan: Review) -> str:
    if not plan.inline:
        raise ValueError("This operation requires an interactive terminal.")
    try:
        output = _capture(plan.args, plan.checkout).strip()
    except (OSError, subprocess.SubprocessError, UnicodeError) as error:
        raise ValueError("No report available. Open the reviewed command in the terminal for diagnostics.") from error
    if not output:
        raise ValueError("No report returned. Use the terminal to check the selected host.")
    return output


def command(task: Task, checkout: str, remote: str, value: str, *, step: str | None = None) -> list[str]:
    if not value.isprintable():
        raise ValueError("Remove control characters from the fields.")
    args = ["devenv", "shell", "luxnix", *task.args]
    if task.field == PROFILE:
        if not value.startswith("/"):
            raise ValueError("Select an existing profile using its absolute Linux path.")

    elif task.field == HOST:
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", value):
            raise ValueError("Enter an inventory hostname, for example laptop-01.")

    if task.field == RECOVERY_DEVICE:
        args.extend(device_args(step, value or None))
    elif task.field:
        args.append(value)
    result = transport(args, checkout, remote, True)
    if task.field == PROFILE and not remote and not Path(value).is_file():
        raise ValueError("Select an existing profile using its absolute Linux path.")
    return result


# Keep the console visible on failure, including when started by pythonw.exe.
_RUN = """import subprocess, sys
try:
    code = subprocess.call(sys.argv[2:], cwd=sys.argv[1] or None)
    print()
    print('LuxNix exited with code', code)
except OSError as error:
    print(error)
    code = 1
input('Press Enter to close this window.')
sys.exit(code)
"""


# Terminal clients can detach or exit successfully without creating a PTY.
# Exactly one interactive child can claim the pending launch, even if a
# desktop service starts an earlier terminal after the timeout.
_LINUX_RUN = (
    """import os, sys
ticket = sys.argv.pop(1)
if not all(os.isatty(fd) for fd in (0, 1, 2)):
    sys.exit(1)
try:
    os.rename(ticket, ticket + ".ready")
except FileNotFoundError:
    sys.exit(0)
"""
    + _RUN
)
_TERMINALS = (
    ("x-terminal-emulator", "-e"),
    ("gnome-terminal", "--"),
    ("konsole", "--separate", "-e"),
    ("kitty", "--"),
    ("alacritty", "-e"),
    ("xterm", "-e"),
)
_START_TIMEOUT = 4.0


def _linux_terminal(args: list[str], working_dir: str) -> None:
    env = os.environ.copy()
    # Devenv libraries can be incompatible with the desktop's Qt/GTK runtime.
    env.pop("LD_LIBRARY_PATH", None)
    failures = []
    with tempfile.TemporaryDirectory(prefix="luxnix-terminal-") as directory:
        ticket = Path(directory) / "pending"
        ready = ticket.with_suffix(".ready")
        ticket.touch(mode=0o600)
        runner = [sys.executable, "-I", "-c", _LINUX_RUN, str(ticket), working_dir, *args]
        for name, *flags in _TERMINALS:
            terminal = shutil.which(name)
            if not terminal:
                continue
            try:
                process = subprocess.Popen([terminal, *flags, *runner], env=env, start_new_session=True)
            except OSError as error:
                failures.append(f"{name} ({error.strerror or error})")
                continue
            deadline = time.monotonic() + _START_TIMEOUT
            while not ready.exists():
                status = process.poll()
                if status:
                    failures.append(f"{name} (exit {status})")
                    break
                if time.monotonic() >= deadline:
                    failures.append(f"{name} (no interactive terminal)")
                    break
                time.sleep(0.05)
            if ready.exists():
                return
        # Revoke the ticket before reporting failure. A delayed terminal
        # must never start a second encryption workflow after a manual retry.
        try:
            ticket.unlink()
        except FileNotFoundError:
            if ready.exists():
                return
    if not failures:
        raise OSError("No supported terminal found. Install xterm or copy the reviewed command.")
    raise OSError(
        "Could not open an interactive terminal. "
        + ", ".join(failures)
        + ". Check your desktop session or run the reviewed command in a terminal."
    )


def launch(args: list[str], checkout: str) -> None:
    program = shutil.which(args[0])
    if not program:
        raise OSError(f"Install {args[0]} and make it available on PATH.")
    working_dir = "" if args[0] == "ssh" else checkout
    args = [program, *args[1:]]
    if sys.platform == "darwin":
        script = """on run argv
            tell application "Terminal"
                activate
                do script (item 1 of argv)
            end tell
        end run"""
        result = subprocess.run(
            ["/usr/bin/osascript", "-e", script, preview(args, working_dir)], capture_output=True, text=True
        )
        if result.returncode:
            raise OSError(result.stderr.strip() or "Allow LuxNix to open Terminal in System Settings.")
    elif sys.platform == "win32":
        python = Path(sys.executable).with_name("python.exe")
        subprocess.Popen(
            [str(python), "-I", "-c", _RUN, working_dir, *args], creationflags=subprocess.CREATE_NEW_CONSOLE
        )
    else:
        _linux_terminal(args, working_dir)


def initial_checkout() -> str:
    source = Path(__file__).resolve().parents[1]
    return next((str(p) for p in (Path.cwd(), source) if (p / "devenv.nix").is_file()), "")


def preview(args: list[str], checkout: str) -> str:
    if args[0] == "ssh":
        return args[-1]
    return (f"cd {shlex.quote(checkout)} && " if checkout else "") + shlex.join(args)


def main() -> None:
    try:
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
    except ImportError:
        tk = None
    if tk is not None:
        try:
            root = tk.Tk()
        except tk.TclError:
            tk = None
    if tk is None:
        if sys.platform in {"linux", "darwin"}:
            from lx_administration.gui_browser import run

            return run()
        raise SystemExit("LuxNix needs a graphical desktop with Tk.")

    root.title("LuxNix Setup and Administration")
    style = ttk.Style(root)
    if sys.platform.startswith("linux"):
        style.theme_use("clam")
        for widget in ("TFrame", "TLabel", "TRadiobutton", "TCheckbutton"):
            style.configure(widget, background="#ffffff", foreground="#172c48")
        style.configure("Next.TButton", background="#155baa", foreground="white", padding=(12, 6))
        style.map("Next.TButton", background=[("active", "#104883")])
    style.configure("Title.TLabel", font=("TkDefaultFont", 17, "bold"))
    style.configure("Task.TRadiobutton", font=("TkDefaultFont", 11, "bold"))
    header = tk.Frame(root, bg="#143967", padx=26, pady=17)
    header.pack(fill="x")
    tk.Label(
        header, text="LuxNix  /  Setup and administration", font=("TkDefaultFont", 15, "bold"), fg="white", bg="#143967"
    ).pack(side="left")
    progress = tk.Label(header, bg="#143967", fg="#d4e8ff")
    progress.pack(side="right")
    body = ttk.Frame(root, padding=(28, 16))
    body.pack(fill="both", expand=True)
    ttk.Separator(root).pack(fill="x")
    footer = ttk.Frame(root, padding=(22, 14))
    footer.pack(fill="x")
    linux = sys.platform.startswith("linux")
    selection = tk.IntVar()
    use_ssh = tk.BooleanVar(value=not linux)
    destination = tk.StringVar()
    local_path = tk.StringVar(value=initial_checkout())
    remote_path = tk.StringVar()
    inputs = {}
    encryption_step = tk.StringVar(value="status")
    launch_ram = tk.BooleanVar()
    page = 0

    def field(label, variable, browse=None):
        row = ttk.Frame(body)
        row.pack(fill="x", pady=5)
        ttk.Label(row, text=label, width=29, wraplength=220).pack(side="left")
        ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)
        if browse:

            def choose():
                if path := browse(parent=root):
                    variable.set(path)

            ttk.Button(row, text="Browse…", command=choose).pack(side="right", padx=(8, 0))

    def remote_picker(parent):
        target = destination.get().strip()
        if not target:
            messagebox.showwarning("SSH destination", "Enter the host to browse first.", parent=parent)
            return ""
        dialog = tk.Toplevel(parent)
        dialog.title("Model weights · " + target)
        dialog.transient(parent)
        dialog.grab_set()
        status = ttk.Label(dialog, text="Opening the selected host…", padding=10, wraplength=560)
        status.pack(anchor="w")
        pane = ttk.Frame(dialog, padding=(10, 0))
        pane.pack(fill="both", expand=True)
        files = tk.Listbox(pane, width=70, height=17, exportselection=False)
        scroll = ttk.Scrollbar(pane, command=files.yview)
        files.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        files.pack(fill="both", expand=True)
        chosen = ""
        paths = []

        poll = None

        def close():
            if poll is not None:
                dialog.after_cancel(poll)
            dialog.destroy()

        dialog.protocol("WM_DELETE_WINDOW", close)

        def load(directory):
            files.delete(0, "end")
            paths.clear()
            status.configure(text="Opening " + (directory or "home") + " on " + target + "…")
            pool = ThreadPoolExecutor(max_workers=1)
            result = pool.submit(browse_weights, remote_path.get(), target, directory)
            pool.shutdown(wait=False)

            def done():
                nonlocal poll
                poll = None
                if not result.done():
                    poll = dialog.after(60, done)
                elif result.exception():
                    status.configure(text=str(result.exception()))
                    if directory:
                        files.insert("end", "↑  Return to parent")
                        paths.append((PurePosixPath(directory).parent, True))
                else:
                    listing = result.result()
                    folder = listing.directory
                    status.configure(text=str(folder))
                    if folder.parent != folder:
                        files.insert("end", "↑  Parent folder")
                        paths.append((folder.parent, True))
                    for is_dir, names in ((True, listing.folders), (False, listing.files)):
                        for name in names:
                            files.insert("end", name + ("/" if is_dir else ""))
                            paths.append((folder / name, is_dir))

            done()

        def select(event=None):
            nonlocal chosen
            if files.curselection():
                path, is_dir = paths[files.curselection()[0]]
                if is_dir:
                    load(str(path))
                else:
                    chosen = str(path)
                    close()

        files.bind("<Double-Button-1>", select)
        files.bind("<Return>", select)
        ttk.Button(dialog, text="Open", command=select).pack(side="right", padx=10, pady=10)
        ttk.Button(dialog, text="Cancel", command=close).pack(side="right")
        load("")
        parent.wait_window(dialog)
        return chosen

    def show(step):
        nonlocal page
        index = selection.get()
        task = OPTIONS[index]
        remote = task.ssh and use_ssh.get()
        checkout = (remote_path if remote else local_path).get() if task.checkout else ""
        if (index, remote) not in inputs:
            inputs[index, remote] = [tk.StringVar() for _ in task.fields]
        entries = inputs[index, remote]
        if step == 2:
            try:
                target = destination.get().strip() if remote else ""
                if remote and not target:
                    raise ValueError("Enter an SSH destination.")
                plan = review(
                    task,
                    checkout,
                    target,
                    [entry.get() for entry in entries],
                    step=encryption_step.get(),
                    ram=launch_ram.get(),
                )
            except ValueError as error:
                messagebox.showwarning("Check the destination", str(error), parent=root)
                return

        cancel.configure(text="Cancel")
        page = step
        for widget in body.winfo_children():
            widget.destroy()
        progress.configure(text=f"Step {step + 1} of 3")
        back.configure(state="normal" if step else "disabled")
        forward.configure(text="Next  ›", command=lambda: show(page + 1))
        title = (
            "What would you like to do?",
            task.title,
            "Review your share" if task.action == "share" else "Review before launching",
        )[step]
        ttk.Label(body, text=title, style="Title.TLabel").pack(anchor="w", pady=(0, 8))
        if step == 0:
            tabs = ttk.Notebook(body)
            tabs.pack(fill="both", expand=True)
            for name, group in GROUPS.items():
                panel = ttk.Frame(tabs, padding=8)
                tabs.add(panel, text=name)
                for option in group:
                    ttk.Radiobutton(
                        panel,
                        text=option.title,
                        value=OPTIONS.index(option),
                        variable=selection,
                        style="Task.TRadiobutton",
                    ).pack(anchor="w", pady=(5, 1))
                    ttk.Label(panel, text=option.description, wraplength=630).pack(anchor="w", padx=24)
                if task in group:
                    tabs.select(panel)

            def select_group(event):
                active = GROUPS[tabs.tab("current", "text")]
                if OPTIONS[selection.get()] not in active:
                    selection.set(OPTIONS.index(active[0]))

            tabs.bind("<<NotebookTabChanged>>", select_group)
        elif step == 1:
            ttk.Label(body, text=task.description, wraplength=630).pack(anchor="w", pady=(0, 10))
            if task.ssh and linux:
                ttk.Checkbutton(
                    body, text="Connect to another Linux machine over SSH", variable=use_ssh, command=lambda: show(1)
                ).pack(anchor="w", pady=6)
            if remote:
                field("SSH destination (user@host)", destination)
                ttk.Label(body, text=SSH_HINT, wraplength=630).pack(anchor="w")
            if task.checkout:
                field(
                    "Trusted LuxNix checkout",
                    remote_path if remote else local_path,
                    None if remote else filedialog.askdirectory,
                )
            for label, variable in zip(task.fields, entries, strict=True):
                browse = filedialog.askopenfilename if not remote and label == PROFILE else None
                if label == gui_models.WEIGHTS:
                    browse = (
                        remote_picker
                        if remote
                        else lambda parent: filedialog.askopenfilename(
                            parent=parent,
                            title="Select staged model weights",
                            filetypes=[("EndoReg weights", tuple("*" + ext for ext in gui_models.EXTENSIONS))],
                        )
                    )
                field(label, variable, browse)
            if task.action == "encrypt":
                offer = ttk.Checkbutton(body, text=RAM_HINT, variable=launch_ram)

                def sync_ram():
                    enabled = encryption_step.get() in RAM_STEPS
                    if not enabled:
                        launch_ram.set(False)
                    offer.configure(state="normal" if enabled else "disabled")

                for key, (description, _) in STEPS.items():
                    ttk.Radiobutton(
                        body,
                        text=STEP_LABELS.get(key, key.title()) + "  ·  " + description,
                        value=key,
                        variable=encryption_step,
                        command=sync_ram,
                    ).pack(anchor="w", pady=3)
                sync_ram()
                offer.pack(anchor="w", pady=8)
                ttk.Label(
                    body,
                    text="Keep a tested independent backup. Verify disks and approve changes in the terminal.",
                    wraplength=630,
                ).pack(anchor="w")
            if task.action == "setup":
                ttk.Label(body, text="The Linux machine needs Nix, devenv and a reviewed LuxNix checkout.").pack(
                    anchor="w", pady=12
                )
        else:
            ttk.Label(body, text=task.title).pack(anchor="w")
            ttk.Label(body, text=task.description, wraplength=630).pack(anchor="w", pady=(4, 12))
            if not plan.share:
                ttk.Label(body, text=f"Run on   {target or 'This computer'}", wraplength=630).pack(anchor="w")
            box = tk.Text(
                body,
                height=10 if plan.share else 6,
                width=70,
                padx=10,
                pady=10,
                wrap="word",
                relief="solid",
                borderwidth=1,
            )
            box.insert("1.0", plan.summary)
            box.configure(state="disabled")
            box.pack(fill="x", pady=12)
            if plan.share:

                def save(extension):
                    path = filedialog.asksaveasfilename(
                        parent=root, initialfile="lx-annotate." + extension, defaultextension="." + extension
                    )
                    if path:
                        content = plan.share.shortcut if extension == "url" else plan.summary
                        try:
                            with Path(path).open("xb") as stream:
                                stream.write(content.encode())
                        except FileExistsError:
                            messagebox.showwarning("File exists", "Choose a new file name.", parent=root)
                            return
                        except OSError as error:
                            messagebox.showerror("Could not save", str(error), parent=root)
                            return
                        progress.configure(text="Saved " + Path(path).name)
                        cancel.configure(text="Finish")

                ttk.Button(body, text="Save instructions", command=lambda: save("txt")).pack(anchor="w")
                forward.configure(text=plan.button, command=lambda: save("url"))
                return

            def start(inline=False, reviewed=plan):
                buttons = (forward, cancel, back, here) if plan.inline else (forward, cancel, back)
                for button in buttons:
                    button.configure(state="disabled")
                progress.configure(text="Reading result…" if inline else "Opening terminal…")
                pool = ThreadPoolExecutor(max_workers=1)
                result = pool.submit(report, plan) if inline else pool.submit(launch, reviewed.args, reviewed.checkout)
                pool.shutdown(wait=False)

                def check():
                    if not result.done():
                        root.after(50, check)
                        return
                    if inline or result.exception():
                        for button in buttons:
                            button.configure(state="normal")
                    if error := result.exception():
                        progress.configure(text="Review before launching")
                        messagebox.showerror("Could not run command", str(error), parent=root)
                        return
                    if inline:
                        box.configure(state="normal")
                        box.delete("1.0", "end")
                        prefix = plan.resume.summary + "\n\n" if plan.resume else ""
                        box.insert("1.0", prefix + result.result())
                        box.configure(state="disabled", height=11)
                        progress.configure(text="Result")
                        here.configure(text="Copy result", command=lambda: copy_result(result.result()))
                        if plan.resume:
                            forward.configure(text=plan.resume.button, command=lambda: start(reviewed=plan.resume))
                        else:
                            forward.configure(text="Finish", command=root.destroy)
                        return
                    forward.configure(text="Finish", state="normal", command=root.destroy)
                    progress.configure(text="Continue in the terminal")

                check()

            def copy_result(text):
                root.clipboard_clear()
                root.clipboard_append(text)
                progress.configure(text="Copied")

            if plan.inline:
                here = ttk.Button(body, text="Show result here", command=lambda: start(True))
                here.pack(anchor="w")
                ttk.Label(body, text="Or use the terminal button below for an interactive session.").pack(anchor="w")
            else:
                ttk.Label(
                    body,
                    text="Continue in the terminal for credentials and approvals. "
                    "Closing this window will leave the terminal running.",
                    wraplength=630,
                ).pack(anchor="w")

            forward.configure(text=plan.button, command=start)

    cancel = ttk.Button(footer, text="Cancel", command=root.destroy)
    cancel.pack(side="right")
    forward = ttk.Button(footer, style="Next.TButton")
    forward.pack(side="right", padx=8)
    back = ttk.Button(footer, text="‹  Back", command=lambda: show(page - 1))
    back.pack(side="right")
    show(0)
    root.update_idletasks()
    root.minsize(max(720, root.winfo_reqwidth()), max(530, root.winfo_reqheight()))
    root.mainloop()


if __name__ == "__main__":
    main()
