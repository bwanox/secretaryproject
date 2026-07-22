import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.automation.app_workflows import lookup_workflow
from app.automation.task_agent import TaskAgent


def _make_agent() -> TaskAgent:
    agent = TaskAgent.__new__(TaskAgent)
    agent._planned_actions = []
    agent._completed_actions = []
    agent._failed_action_keys = set()
    agent._target_app_lock = "Visual Studio Code"
    agent._current_goal = ""
    return agent


def test_action_key_distinguishes_shell_commands() -> None:
    mkdir_key = TaskAgent._action_key({"action": "shell.run", "command": "mkdir -p ~/Desktop/homeproject"})
    code_key = TaskAgent._action_key({"action": "shell.run", "command": "code -n ~/Desktop/homeproject"})

    assert mkdir_key != code_key
    assert mkdir_key.startswith("shell.run:")
    assert code_key.startswith("shell.run:")


def test_next_planned_action_keeps_second_shell_run_after_first_completes() -> None:
    agent = _make_agent()
    goal = "open vscode, then start new project in new window in desktop called homeproject"
    agent._current_goal = goal
    agent._planned_actions = [
        {"action": "shell.run", "command": "mkdir -p ~/Desktop/homeproject"},
        {"action": "shell.run", "command": "code -n ~/Desktop/homeproject"},
        {"action": "focus_app", "application": "Visual Studio Code"},
    ]

    first = agent._next_planned_action(goal)
    assert first == {"action": "shell.run", "command": "mkdir -p ~/Desktop/homeproject"}

    agent._completed_actions.append(TaskAgent._action_key(first))
    agent._planned_actions.pop(0)

    second = agent._next_planned_action(goal)
    assert second == {"action": "shell.run", "command": "code -n ~/Desktop/homeproject"}


def test_vscode_new_project_workflow_uses_new_window_command() -> None:
    goal = "open vscode, then start new project in new window in desktop called homeproject"
    workflow = lookup_workflow(goal)

    assert workflow is not None
    assert workflow[0]["command"] == "mkdir -p ~/Desktop/homeproject"
    assert workflow[1]["command"] == "code -n ~/Desktop/homeproject"
    assert workflow[2] == {"action": "wait", "seconds": 1, "reason": "allow VSCode window to open"}
    assert workflow[3] == {"action": "focus_app", "application": "Visual Studio Code"}
