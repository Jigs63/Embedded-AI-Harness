# Code Snippet python-10
"""Manually verify libgpiod v1 open-drain lines with a meter.

Connect only 10k pull-ups to 3.3V for testing; do not connect the ESP32 yet.
Run from the repository root after copying pi/gpio_controller.py.
"""
import time
from pi.gpio_controller import GPIOController


def main():
    with GPIOController("/dev/gpiochip0", "open_drain") as gpio:
        # Ensure both outputs are initially released.
        gpio.set(259, 1)
        gpio.set(260, 1)
        for label, offset in (("BOOT PI3", 259), ("EN PI4", 260)):
            print(f"{label}: released for 3 seconds", flush=True)
            time.sleep(3)
            try:
                print(f"{label}: LOW for 3 seconds", flush=True)
                gpio.set(offset, 0)
                time.sleep(3)
            finally:
                gpio.set(offset, 1)
            print(f"{label}: released for 3 seconds", flush=True)
            time.sleep(3)


if __name__ == "__main__":
    main()
