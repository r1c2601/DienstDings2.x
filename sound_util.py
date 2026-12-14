import os
import sys


def play_scan_sound(kind: str = "ok") -> None:
    """Akustisches Feedback beim Scan; faellt bei fehlendem Audio-Geraet still ab."""
    try:
        if os.name == "nt":
            import winsound

            if kind == "ok":
                winsound.Beep(1050, 90)
            elif kind == "manual":
                winsound.Beep(520, 260)
            else:
                winsound.MessageBeep(winsound.MB_ICONHAND)
        else:
            sys.stdout.write("\a")
            sys.stdout.flush()
    except Exception:
        pass
