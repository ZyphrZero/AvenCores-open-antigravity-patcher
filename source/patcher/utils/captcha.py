import random

from patcher.i18n import t
from patcher.utils.console import warn, hint, color, COLOR_CYAN


def generate_math_captcha():
    """Generate a unique math CAPTCHA (addition of two two-digit numbers).

    Returns:
        tuple[str, str]: (human readable question, expected answer string).
    """
    a = random.randint(10, 99)
    b = random.randint(10, 99)
    question = f"{a} + {b} = ?"
    answer = str(a + b)
    return question, answer


def confirm_with_captcha(message):
    """Show a warning and require the user to solve a math CAPTCHA.

    Args:
        message: Context/prompt shown to the user (e.g. the action they
            are about to confirm).

    Returns:
        bool: True if the user solved the CAPTCHA, False if they cancelled
        (empty input or KeyboardInterrupt).
    """
    # Local import avoids a circular dependency: captcha.py is used by
    # patcher modules, while cli.py imports those same modules.
    from patcher.cli import _read_console_line

    warn(t("Warning: this file appears to be already patched.", "警告：该文件似乎已经应用过补丁。"))
    warn(t("Re-patching is most likely unnecessary and may cause issues.", "重复打补丁通常没有必要，且可能引发异常。"))
    warn(t("If you are sure, solve the CAPTCHA below to proceed.", "如确认继续，请计算下方算术验证码："))
    hint(t("Leave the answer empty and press Enter to return to the main menu.", "直接留空并按 Enter 键可返回主菜单。"))

    while True:
        question, expected = generate_math_captcha()
        print(f"  [?] {message}")
        ans_label = t("answer", "输入答案")
        prompt = f"        {question} ({color(ans_label, COLOR_CYAN)}): "

        try:
            raw = _read_console_line(prompt).strip()
        except (EOFError, KeyboardInterrupt):
            return False

        if not raw:
            return False

        if raw == expected:
            return True

        warn(t("Incorrect answer. Try again with a new CAPTCHA.", "答案错误，请重新计算新验证码。"))
