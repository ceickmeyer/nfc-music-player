import time
from mfrc522 import SimpleMFRC522
import RPi.GPIO as GPIO


class NFCReader:
    """RC522 reader that only reads tag UIDs and self-heals if the chip loses its config.

    The chip is configured once by MFRC522_Init (TModeReg=0x8D, antenna on). A brownout
    or glitch resets it to defaults and it silently stops seeing tags, so we check those
    registers periodically and re-initialise when they're wrong.
    """

    HEALTH_CHECK_INTERVAL = 5.0   # seconds between register sanity checks
    REINIT_AFTER_MISSES = 20      # also re-init after this many empty polls in a row (~10s)

    def __init__(self):
        GPIO.setwarnings(False)
        self.reader = SimpleMFRC522()
        self.chip = self.reader.READER
        self.misses = 0
        self.last_health_check = time.monotonic()

    def _poll_uid(self):
        chip = self.chip
        # WUPA (REQALL) wakes tags in IDLE or HALT. A tag left in READY by the previous
        # poll ignores the first request and drops to IDLE, so try twice.
        for _ in range(2):
            status, _ = chip.MFRC522_Request(chip.PICC_REQALL)
            if status != chip.MI_OK:
                continue
            status, uid = chip.MFRC522_Anticoll()
            if status == chip.MI_OK:
                return self.reader.uid_to_num(uid)
        return None

    def _chip_healthy(self):
        try:
            tmode = self.chip.Read_MFRC522(self.chip.TModeReg)
            txctl = self.chip.Read_MFRC522(self.chip.TxControlReg)
            return tmode == 0x8D and (txctl & 0x03) == 0x03
        except Exception:
            return False

    def reinit(self, reason):
        print(f"🔧 Re-initialising NFC reader ({reason})")
        try:
            self.chip.MFRC522_Init()
        except Exception as e:
            print(f"NFC re-init failed: {e}")
        self.misses = 0
        self.last_health_check = time.monotonic()

    def read_tag(self):
        now = time.monotonic()
        if now - self.last_health_check >= self.HEALTH_CHECK_INTERVAL:
            self.last_health_check = now
            if not self._chip_healthy():
                self.reinit("chip registers reset, likely a power dip")

        try:
            uid = self._poll_uid()
        except Exception as e:
            print(f"NFC read error: {e}")
            uid = None

        if uid:
            self.misses = 0
            return str(uid)

        self.misses += 1
        if self.misses >= self.REINIT_AFTER_MISSES:
            # Quiet periodic reset while idle; cheap and harmless
            try:
                self.chip.MFRC522_Init()
            except Exception as e:
                print(f"NFC re-init failed: {e}")
            self.misses = 0
        return None

    def cleanup(self):
        try:
            GPIO.cleanup()
        except Exception:
            pass
