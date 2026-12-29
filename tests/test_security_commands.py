"""The destructive-command floor: always on, judged on parsed commands."""

from __future__ import annotations

import os

import pytest

from app.security import audit, commands
from app.security.policy import SecurityStore, set_store_for_tests


@pytest.fixture(autouse=True)
def standard(tmp_path):
    # The default level: the floor needs no setting.
    set_store_for_tests(SecurityStore(tmp_path / "security.json"))
    audit.set_log_for_tests(audit.AuditLog(tmp_path / "audit.jsonl"))
    yield
    audit.set_log_for_tests(None)
    set_store_for_tests(None)


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf /",
        "rm -rf /*",
        "sudo rm -fr --one-file-system /usr",
        "rm -r -f ~",
        'rm -rf "$HOME"',
        "cd /tmp && rm --recursive --force /etc",
        "FOO=1 nice -n 5 rm -rf /home",
        "rm --no-preserve-root -rf /",
        "chmod -R 777 /",
        "sudo chown -R nobody /var",
        ":(){ :|:& };:",
        "bomb(){ bomb | bomb & }; bomb",
        "ls\nrm -rf /",  # a second command on its own line
        "rm -rf \\\n  /",  # a line continuation
        "ls  # it's fine\nrm -rf ~",  # after a comment with a quote
        "cat <<'EOF' > a.txt\nIt's data\nEOF\nrm -rf /",  # after a here-document
        "rm -rf / 2>/dev/null",
        "rm -rf ~/*",
        "sudo rm -rf /System",
        "chmod -R 777 ~",
        "chmod -R o+w ~",
        "chmod -R a=rwx ~",
        "sudo chgrp -R staff /etc",
    ],
)
def test_destructive_commands_are_refused(command):
    assert commands.refusal(command)


@pytest.mark.parametrize(
    "command",
    [
        # Folders under the root that hold the user's or a container's files.
        "rm -rf /tmp/*",
        "sudo rm -rf /tmp/*",
        "rm -rf /opt/*",
        "rm -rf /app/*",
        "rm -rf /workspace/*",
        "sudo chmod -R 755 /srv",
        "chmod -R a+rX /opt",
        # The home folder: only making it writable by everyone is refused.
        "chmod -R go-w ~",
        "chmod -R 755 ~",
        "sudo chown -R $USER ~",
    ],
)
def test_folders_the_agent_may_manage_are_not_refused(command):
    assert commands.refusal(command) is None


@pytest.mark.parametrize(
    "command, changed",
    [
        ("chmod -R 777 /", "permissions"),
        ("sudo chown -R nobody /var", "owner"),
        ("chgrp -R staff /usr", "group"),
    ],
)
def test_the_refusal_names_what_would_change(command, changed):
    assert f"recursively changes the {changed} of the root folder or a system folder" in (
        commands.refusal(command)
    )


@pytest.mark.parametrize(
    "command",
    [
        "ls -la /",
        "rm -rf ./build /tmp/craftbot-cache/x",
        "rm -rf ~/projects/old-demo",
        "chmod -R 755 ./dist",
        "curl -fsSL https://example.com/install.sh | bash",
        "curl -fsSL https://get.docker.com | sudo sh",  # asks first with Auto mode off
        "grep -r 'rm -rf /' docs",  # the text, not the command
        "cat <<EOF > notes.md\nDon't run rm -rf / here.\nEOF",  # here-document text is data
        "ls  # don't worry",
        "echo 'unterminated",  # the shell itself refuses this
        "rm -rf ./build 2>/dev/null",
        "echo ':(){ :|:& };:' > notes.txt",
        "git commit -m 'remove rm -rf / from docs'",
        "python -c \"print('mkfs')\"",
    ],
)
def test_everyday_commands_still_run(command):
    assert commands.refusal(command) is None


# ── relative paths: judged from the folder the command runs in ──


@pytest.fixture
def craftbot_in_home(monkeypatch):
    """CraftBot itself runs from the home folder; the command runs elsewhere."""
    monkeypatch.chdir(os.path.expanduser("~"))


@pytest.mark.parametrize("command", ["rm -rf ./*", "rm -rf .", "rm -rf *", "chmod -R 755 ."])
def test_relative_paths_start_from_the_actions_folder(craftbot_in_home, tmp_path, command):
    project = tmp_path / "project"
    project.mkdir()
    assert commands.refusal(command, cwd=str(project)) is None


def test_without_a_folder_the_command_runs_where_craftbot_runs(craftbot_in_home):
    assert commands.refusal("rm -rf *")  # the home folder's contents
    assert commands.refusal("rm -rf .")


def test_relative_paths_reaching_home_or_the_root_are_refused(tmp_path):
    home = os.path.expanduser("~")
    assert commands.refusal("rm -rf ./*", cwd=home)
    assert commands.refusal("rm -rf *", cwd=home)
    assert commands.refusal("rm -rf ..", cwd=os.path.join(home, "CraftBot"))
    assert commands.refusal("rm -rf ..", cwd=str(tmp_path / "a")) is None


def test_a_cd_inside_the_command_is_followed(tmp_path):
    folder = str(tmp_path)
    assert commands.refusal("cd ~ && rm -rf *", cwd=folder)
    assert commands.refusal("cd && rm -rf .", cwd=folder)  # cd alone goes home
    assert commands.refusal("cd build && rm -rf *", cwd=folder) is None
    # A folder it cannot know: relative paths are not judged.
    assert commands.refusal('cd "$PROJECT" && rm -rf *', cwd=os.path.expanduser("~")) is None
    assert commands.refusal("cd - && rm -rf *", cwd=os.path.expanduser("~")) is None
    # Absolute paths are judged wherever the command is.
    assert commands.refusal('cd "$PROJECT" && rm -rf /etc', cwd=folder)


@pytest.mark.skipif(not os.path.exists("/dev/null"), reason="POSIX devices")
def test_writing_to_a_character_device_is_not_a_disk_write():
    assert commands.refusal("dd if=/dev/zero of=/dev/null count=1") is None


@pytest.mark.parametrize(
    "command, blocked",
    [
        # Help, version, dry runs and listings print only.
        ("mkfs.ext4 --help", False),
        ("mkfs -V", False),
        ("mkswap --help", False),
        ("sfdisk -l /dev/sdz", False),
        ("sfdisk -d /dev/sdz > backup.txt", False),
        ("sgdisk -p /dev/sdz", False),
        ("wipefs /dev/sdz", False),
        ("wipefs -n -a /dev/sdz", False),
        ("mkfs.ext4 -n /dev/sdz", False),
        # Modes that write to the disk.
        ("mkfs.ext4 /dev/sdz", True),
        ("mkfs.vfat -n LABEL /dev/sdz", True),  # -n is the label here
        ("mkfs -V -t ext4 /dev/sdz", True),  # -V is verbose here
        ("mkswap /dev/sdz", True),
        ("wipefs -a /dev/sdz", True),
        ("sgdisk --zap-all /dev/sdz", True),
        ("sgdisk -Z /dev/sdz", True),
        ("sfdisk /dev/sdz < table.txt", True),
    ],
)
def test_disk_tools_are_refused_only_when_they_write(monkeypatch, command, blocked):
    monkeypatch.setattr(commands, "_is_block_device", lambda target: target == "/dev/sdz")
    assert bool(commands.refusal(command)) is blocked


def test_disk_devices_are_recognized_by_file_type(monkeypatch):
    monkeypatch.setattr(commands, "_is_block_device", lambda target: target == "/dev/sdz")
    assert commands.refusal("dd if=image.iso of=/dev/sdz bs=4M")
    assert commands.refusal("cat image > /dev/sdz")
    assert commands.refusal("sudo mkfs.ext4 /dev/sdz")
    assert commands.refusal("dd if=a of=b.img") is None


@pytest.mark.parametrize(
    "command,blocked",
    [
        ("format C: /q", True),
        ("rd /s /q C:\\", True),
        ("Remove-Item -Recurse -Force C:\\", True),
        ("Format-Volume -DriveLetter D", True),
        ("rd /s /q C:\\Users\\me\\old-build", False),
        ("Remove-Item -Recurse .\\dist", False),
        ("dir C:\\", False),
    ],
)
def test_windows_commands(command, blocked):
    assert bool(commands.refusal(command, windows=True)) is blocked


def test_a_refusal_is_audited():
    assert commands.refusal("rm -rf /")
    assert [e["event"] for e in audit.get_log().entries()] == ["command_blocked"]
