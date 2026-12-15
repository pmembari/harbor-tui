"""Local job budgets. Disk budget is a per-file guard, not a filesystem quota."""
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from textual.screen import ModalScreen
from textual.containers import Vertical
from textual.widgets import Input, Static, Button

GB = 10**9
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home()/".config")))/"tui-platform"/"resources.json"

def load():
    defaults = {"processing_ram": 50, "ide_ram": 8, "processing_disk": 100}
    try:
        data = json.loads(CONFIG.read_text())
        for key, maximum in (("processing_ram",50),("ide_ram",8),("processing_disk",1000000)):
            value = int(data.get(key,defaults[key]))
            if 1 <= value <= maximum:
                defaults[key] = value
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return defaults

def available_memory():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1])*1024
    raise OSError("Cannot determine available RAM")

def scoped_command(args, kind, directory):
    settings = load()
    available = available_memory()
    limit = min(settings[kind+"_ram"]*GB, available-2*GB)
    if limit < 256*1024**2:
        raise ValueError("Insufficient available RAM; reserve 2 GB for the system.")
    if not shutil.which("systemd-run") or not Path("/sys/fs/cgroup/cgroup.controllers").exists():
        raise ValueError("Resource enforcement requires systemd user scopes and cgroups v2.")
    command = ["systemd-run","--user","--scope","--quiet",
               "--unit=tui-"+kind+"-"+uuid.uuid4().hex,
               "-p", "MemoryMax="+str(limit), "-p", "MemorySwapMax=0"]
    if kind == "processing":
        disk = min(settings["processing_disk"]*GB, shutil.disk_usage(directory).free-GB)
        if disk <= 0:
            raise ValueError("Insufficient disk space; reserve 1 GB.")
        command += ["-p","LimitFSIZE="+str(disk)]
    return command+["--"]+list(args)

class ResourceBudget(ModalScreen):
    CSS = """
    ResourceBudget { align: center middle; }
    ResourceBudget > Vertical { width: 76; height: auto; max-height: 95%; padding: 1 2; border: solid $accent; background: $surface; }
    """
    def compose(self):
        data = load()
        with Vertical():
            yield Static("Resource budgets (decimal GB)")
            yield Static("Processing RAM (1–50 GB)")
            yield Input(str(data["processing_ram"]),type="integer",id="budget-processing")
            yield Static("IDE RAM (1–8 GB)")
            yield Input(str(data["ide_ram"]),type="integer",id="budget-ide")
            yield Static("Processing disk: maximum individual output file (GB)")
            yield Input(str(data["processing_disk"]),type="integer",id="budget-disk")
            yield Static("RAM capped by available memory minus 2 GB. Disk is not a total quota.",id="budget-status")
            yield Button("Save",id="budget-save",variant="primary")
            yield Button("Cancel",id="budget-cancel")
    def on_button_pressed(self,event):
        if event.button.id == "budget-cancel":
            self.dismiss()
            return
        try:
            values = {}
            for key, widget, maximum in (("processing_ram","processing",50),("ide_ram","ide",8),("processing_disk","disk",1000000)):
                value = int(self.query_one("#budget-"+widget,Input).value)
                if not 1 <= value <= maximum:
                    raise ValueError("Invalid "+key+" budget")
                values[key] = value
            CONFIG.parent.mkdir(parents=True,exist_ok=True)
            temp = CONFIG.with_suffix(".tmp")
            temp.write_text(json.dumps(values,indent=2))
            temp.replace(CONFIG)
            self.dismiss()
        except (ValueError,OSError) as exc:
            self.query_one("#budget-status",Static).update(str(exc))
