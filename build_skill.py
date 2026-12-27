# Fills the sheet ID from config/config.json into the to-do skill, and writes the plugin to build/harmony-todo.
import json, pathlib, shutil
root = pathlib.Path(__file__).resolve().parent
sheet = json.loads((root / "config/config.json").read_text(encoding="utf-8"))["sheet"]
out = root / "build/harmony-todo"
shutil.copytree(root / "todo-skill", out, dirs_exist_ok=True)
skill = out / "skills/todo-list/SKILL.md"
skill.write_text(skill.read_text(encoding="utf-8").replace("{sheet}", sheet), encoding="utf-8", newline="\n")
print("wrote", out)
