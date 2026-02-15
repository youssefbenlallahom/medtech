import argparse
import csv
import ctypes
import os
import time
from datetime import datetime


user32 = ctypes.WinDLL("user32", use_last_error=True)


def now_iso() -> str:
	return datetime.now().astimezone().isoformat(timespec="seconds")


def sanitize_title(value: str) -> str:
	return " ".join((value or "").split())


def get_foreground_window_info():
	hwnd = user32.GetForegroundWindow()
	if not hwnd:
		return None

	length = user32.GetWindowTextLengthW(hwnd)
	buffer = ctypes.create_unicode_buffer(length + 1)
	user32.GetWindowTextW(hwnd, buffer, len(buffer))

	pid = ctypes.c_ulong()
	thread_id = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

	return {
		"hwnd": int(hwnd),
		"thread_id": int(thread_id),
		"pid": int(pid.value),
		"title": sanitize_title(buffer.value),
	}


def ensure_csv_header(csv_path: str):
	file_exists = os.path.exists(csv_path)
	if file_exists and os.path.getsize(csv_path) > 0:
		return

	with open(csv_path, "a", newline="", encoding="utf-8") as file_handle:
		writer = csv.writer(file_handle)
		writer.writerow(
			[
				"timestamp",
				"event",
				"hwnd",
				"pid",
				"thread_id",
				"title",
				"duration_seconds",
			]
		)


def append_event(csv_path: str, event: str, info: dict, duration_seconds: float):
	with open(csv_path, "a", newline="", encoding="utf-8") as file_handle:
		writer = csv.writer(file_handle)
		writer.writerow(
			[
				now_iso(),
				event,
				info.get("hwnd", ""),
				info.get("pid", ""),
				info.get("thread_id", ""),
				info.get("title", ""),
				f"{duration_seconds:.2f}" if duration_seconds >= 0 else "",
			]
		)


def track_activity(csv_path: str, poll_seconds: float, heartbeat_seconds: float):
	ensure_csv_header(csv_path)
	print("Foreground window tracking started.")
	print(f"Logging to: {os.path.abspath(csv_path)}")
	print("Press Ctrl+C to stop.\n")

	current_info = None
	window_start_ts = time.time()
	last_heartbeat_ts = time.time()

	try:
		while True:
			current_ts = time.time()
			info = get_foreground_window_info()

			if info is not None and current_info is None:
				current_info = info
				window_start_ts = current_ts
				append_event(csv_path, "window_start", current_info, 0)
				print(
					f"START | PID={current_info['pid']} | HWND={current_info['hwnd']} | {current_info['title']!r}"
				)

			elif info is not None and current_info is not None and info["hwnd"] != current_info["hwnd"]:
				duration = current_ts - window_start_ts
				append_event(csv_path, "window_end", current_info, duration)
				print(
					f"END   | PID={current_info['pid']} | HWND={current_info['hwnd']} | {duration:.2f}s | {current_info['title']!r}"
				)

				current_info = info
				window_start_ts = current_ts
				append_event(csv_path, "window_start", current_info, 0)
				print(
					f"START | PID={current_info['pid']} | HWND={current_info['hwnd']} | {current_info['title']!r}"
				)

			if (
				current_info is not None
				and heartbeat_seconds > 0
				and (current_ts - last_heartbeat_ts) >= heartbeat_seconds
			):
				duration = current_ts - window_start_ts
				append_event(csv_path, "heartbeat", current_info, duration)
				last_heartbeat_ts = current_ts

			time.sleep(max(0.05, poll_seconds))

	except KeyboardInterrupt:
		stop_ts = time.time()
		if current_info is not None:
			duration = stop_ts - window_start_ts
			append_event(csv_path, "window_end", current_info, duration)
			print(
				f"END   | PID={current_info['pid']} | HWND={current_info['hwnd']} | {duration:.2f}s | {current_info['title']!r}"
			)
		print("\nTracking stopped.")


def parse_args():
	parser = argparse.ArgumentParser(
		description="Local foreground-window activity tracker (Windows only)."
	)
	parser.add_argument(
		"--out",
		default="activity_log.csv",
		help="Output CSV path (default: activity_log.csv)",
	)
	parser.add_argument(
		"--poll",
		type=float,
		default=0.2,
		help="Polling interval in seconds (default: 0.2)",
	)
	parser.add_argument(
		"--heartbeat",
		type=float,
		default=10.0,
		help="Heartbeat write interval in seconds, 0 disables (default: 10)",
	)
	return parser.parse_args()


def main():
	args = parse_args()
	track_activity(
		csv_path=args.out,
		poll_seconds=args.poll,
		heartbeat_seconds=args.heartbeat,
	)


if __name__ == "__main__":
	main()
