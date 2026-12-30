"""Turns the brand colour from the settings into readable button, text and dark mode shades."""

import re

DEFAULT = "#2f4bf2"
WHITE, INK, DARK_PANEL = (255, 255, 255), (20, 23, 43), (27, 31, 51)
READABLE = 4.5  # WCAG AA contrast for text


def brand_style(color):
	color = str(color or "").strip()
	if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
		color = DEFAULT
	rgb = tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))
	on_brand = WHITE if contrast(rgb, WHITE) >= READABLE else INK
	if contrast(rgb, on_brand) < READABLE:
		on_brand = max((WHITE, INK), key=lambda text: contrast(rgb, text))
	return ";".join(
		f"--{name}:{to_hex(value)}"
		for name, value in {
			"brand": rgb,
			"on-brand": on_brand,
			# checked against the tinted backgrounds that portal-modern.css puts behind them
			"brand-ink": shift(rgb, (0, 0, 0), against=mix(WHITE, rgb, 0.10)),
			"brand-ink-dark": shift(rgb, WHITE, against=mix(DARK_PANEL, rgb, 0.26)),
		}.items()
	)


def shift(rgb, towards, against):
	"""Move a colour towards black or white until it can be read on `against`."""
	for step in range(21):
		mixed = mix(rgb, towards, step / 20)
		if contrast(mixed, against) >= READABLE:
			return mixed
	return towards


def mix(a, b, share):
	return tuple(round(x + (y - x) * share) for x, y in zip(a, b, strict=True))


def contrast(a, b):
	light, dark = sorted((luminance(a), luminance(b)), reverse=True)
	return (light + 0.05) / (dark + 0.05)


def luminance(rgb):
	parts = [c / 255 / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in rgb]
	return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def to_hex(rgb):
	return "#" + "".join(f"{c:02x}" for c in rgb)
