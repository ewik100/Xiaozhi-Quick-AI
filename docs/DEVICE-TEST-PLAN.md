# StickS3 device verification checklist

This revision changes two device-facing areas:

- Speaker mute now gates the ES8311 output path with `EnableOutput(false)`; microphone input remains independent.
- User, assistant, and system bubbles use wider wrapped text with compact padding to use the 135 px display more efficiently.

Hardware checks still required:

1. Short-press the USER/B button during an assistant reply. Speaker output should stop immediately; voice input should remain available.
2. Short-press USER/B again. Speaker output should resume at the previous volume.
3. Reboot while muted. The speaker should remain muted.
4. Send short and long Russian prompts. Confirm the full assistant reply wraps, scrolls, and remains readable.
5. Check network/server error messages for complete, readable wrapping.

CI compilation and package validation do not replace these physical-device checks.
