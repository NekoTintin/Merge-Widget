import sys
import os
from urllib.parse import parse_qsl, urlencode
import json
import random
import xbmc
import xbmcaddon
import xbmcplugin
import xbmcvfs
import xbmcgui

# Constants
ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo("id")
PROFILE_DIR = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
DATA_FILE = os.path.join(PROFILE_DIR, "groups.json")
DATA_TMP_FILE = os.path.join(PROFILE_DIR, "groups.json.tmp")

VIDEO_PROPERTIES = [
	"title",
	"originaltitle",
	"plot",
	"year",
	"genre",
	"rating",
	"runtime",
	"playcount",
	"resume",
	"tvshowid",
	"season",
	"episode",
	"showtitle",
	"art",
	"file",
]

# Logging & Plugin Helpers
def log(msg: str, level: int = xbmc.LOGINFO) -> None:
	xbmc.log(f"[{ADDON_ID}] {msg}", level=level)


def safe_end_of_directory(handle: int, succeeded: bool = True, cache_to_disc: bool = True) -> None:
	if handle >= 0:
		xbmcplugin.endOfDirectory(
			handle,
			succeeded=succeeded,
			updateListing=False,
			cacheToDisc=cache_to_disc,
		)


def get_params(string: str) -> dict[str, str]:
	return dict(parse_qsl(string.lstrip("?")))


def build_url(base_url: str, **params: str) -> str:
	return f"{base_url}?{urlencode(params)}"


# JSON-RPC Helpers
def jsonrpc_call(method: str, params: dict) -> dict | None:
	payload = {
		"jsonrpc": "2.0",
		"id": 1,
		"method": method,
		"params": params,
	}
	try:
		raw = xbmc.executeJSONRPC(json.dumps(payload))
		data = json.loads(raw)
		if not isinstance(data, dict):
			return None
		if "error" in data:
			log(f"JSON-RPC error on {method}: {data['error']}", xbmc.LOGERROR)
			return None
		result = data.get("result")
		return result if isinstance(result, dict) else None
	except Exception as e:
		log(f"JSON-RPC exception on {method}: {e}", xbmc.LOGERROR)
		return None


# Final Display
def fetch_source_items(path: str) -> list[dict]:
	if not path:
		return []
	result = jsonrpc_call(
		"Files.GetDirectory",
		{
			"directory": path,
			"media": "video",
			"properties": VIDEO_PROPERTIES,
		},
	)
	if not result:
		return []
	files = result.get("files", [])
	return files if isinstance(files, list) else []


def build_widget_entry(entry: dict) -> tuple[str, xbmcgui.ListItem, bool] | None:
	label = entry.get("label") or entry.get("title")
	url = entry.get("file")
	if not label or not url:
		return None

	is_folder = entry.get("filetype") == "directory"
	item = xbmcgui.ListItem(label=label, offscreen=True)

	tag = item.getVideoInfoTag()
	if entry.get("title"):
		tag.setTitle(entry["title"])
	if entry.get("originaltitle"):
		tag.setOriginalTitle(entry["originaltitle"])
	if entry.get("plot"):
		tag.setPlot(entry["plot"])
	if isinstance(entry.get("year"), int) and entry["year"] > 0:
		tag.setYear(entry["year"])
	if isinstance(entry.get("rating"), (int, float)) and entry["rating"] > 0:
		tag.setRating(float(entry["rating"]))
	if isinstance(entry.get("runtime"), int) and entry["runtime"] > 0:
		tag.setDuration(entry["runtime"])
	if isinstance(entry.get("season"), int) and entry["season"] >= 0:
		tag.setSeason(entry["season"])
	if isinstance(entry.get("episode"), int) and entry["episode"] >= 0:
		tag.setEpisode(entry["episode"])
	if entry.get("showtitle"):
		tag.setTvShowTitle(entry["showtitle"])
	if isinstance(entry.get("playcount"), int):
		tag.setPlaycount(entry["playcount"])

	genres = entry.get("genre")
	if isinstance(genres, list) and genres:
		tag.setGenres(genres)

	resume = entry.get("resume")
	if isinstance(resume, dict) and resume.get("position") and resume.get("total"):
		tag.setResumePoint(float(resume["position"]), float(resume["total"]))

	art = entry.get("art")
	if isinstance(art, dict) and art:
		clean_art = {k: v for k, v in art.items() if isinstance(v, str) and v}
		if clean_art:
			item.setArt(clean_art)

	if not is_folder:
		item.setProperty("IsPlayable", "true")

	return url, item, is_folder


def fetch_addons() -> list[dict]:
	result = jsonrpc_call(
		"Addons.GetAddons",
		{
			"enabled": True,
			"properties": ["name"],
		},
	)
	if not result:
		return []
	addons = result.get("addons", [])
	return [a for a in addons if isinstance(a, dict) and a.get("addonid")]


def browse_plugin_path() -> str:
	dialog = xbmcgui.Dialog()
	addons = fetch_addons()
	if not addons:
		return ""

	labels = [f"{a.get('name') or a['addonid']} ({a['addonid']})" for a in addons]
	sel = dialog.select("Choose an Add-on", labels)
	if sel < 0:
		return ""

	current_url = f"plugin://{addons[sel]['addonid']}/"
	history: list[str] = []
	monitor = xbmc.Monitor()

	while not monitor.abortRequested():
		result = jsonrpc_call(
			"Files.GetDirectory",
			{
				"directory": current_url,
				"media": "video",
			},
		)
		entries = result.get("files", []) if result else []
		if not isinstance(entries, list):
			entries = []

		dirs = [e for e in entries if isinstance(e, dict) and e.get("filetype") == "directory" and e.get("file")]

		options = [f"[OK] Use this source ({current_url})"]
		if history:
			options.append(".. (Back)")
		for d in dirs:
			options.append(f"[Folder] {d.get('label') or d.get('file')}")

		choice = dialog.select(current_url, options)
		if choice < 0:
			return ""
		if choice == 0:
			return current_url

		offset = 1
		if history:
			if choice == 1:
				current_url = history.pop()
				continue
			offset = 2

		picked_dir = dirs[choice - offset]
		history.append(current_url)
		current_url = picked_dir["file"]

	return ""


def open_widget(handle: int, gp: dict) -> None:
	monitor = xbmc.Monitor()
	sources = gp.get("items", [])
	sort_mode = gp.get("sort", "linear")

	log(f"open_widget start handle={handle} gid={gp.get('id')} sources={len(sources)}")

	collected: list[tuple[str, xbmcgui.ListItem, bool]] = []
	seen_urls: set[str] = set()

	for src in sources:
		if monitor.abortRequested():
			log(f"open_widget aborted handle={handle}")
			safe_end_of_directory(handle, succeeded=False, cache_to_disc=False)
			return

		for raw_entry in fetch_source_items(src):
			if monitor.abortRequested():
				log(f"open_widget aborted mid-source handle={handle}")
				safe_end_of_directory(handle, succeeded=False, cache_to_disc=False)
				return

			if not isinstance(raw_entry, dict):
				continue
			built = build_widget_entry(raw_entry)
			if not built:
				continue
			url, item, is_folder = built
			if url in seen_urls:
				continue
			seen_urls.add(url)
			collected.append((url, item, is_folder))

	if sort_mode == "random":
		random.shuffle(collected)

	for url, item, is_folder in collected:
		xbmcplugin.addDirectoryItem(
			handle=handle,
			url=url,
			listitem=item,
			isFolder=is_folder,
		)

	xbmcplugin.setContent(handle, "videos")
	safe_end_of_directory(handle, succeeded=True, cache_to_disc=False)
	log(f"open_widget end handle={handle} gid={gp.get('id')} items={len(collected)}")


# Data Management
def load_data() -> dict:
	if not xbmcvfs.exists(DATA_FILE):
		return {"groups": []}
	try:
		with xbmcvfs.File(DATA_FILE, "r") as f:
			content = f.read()
		data = json.loads(content) if content else {"groups": []}
		if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
			return {"groups": []}
		return data
	except Exception as e:
		log(f"Error loading data: {e}", xbmc.LOGERROR)
		return {"groups": []}


def save_data(data: dict) -> bool:
	try:
		if not xbmcvfs.exists(PROFILE_DIR):
			xbmcvfs.mkdirs(PROFILE_DIR)
		payload = json.dumps(data, indent=2, ensure_ascii=False)
		with xbmcvfs.File(DATA_TMP_FILE, "w") as f:
			f.write(payload)
		if xbmcvfs.exists(DATA_FILE):
			xbmcvfs.delete(DATA_FILE)
		return xbmcvfs.rename(DATA_TMP_FILE, DATA_FILE)
	except Exception as e:
		log(f"Error saving data: {e}", xbmc.LOGERROR)
		return False


# Group Management
def find_group(data: dict, gid: str) -> dict | None:
	for gp in data.get("groups", []):
		if gp.get("id") == gid:
			return gp
	return None


def next_group_id(groups: list[dict]) -> str:
	exist = {gp.get("id") for gp in groups if isinstance(gp, dict)}
	idx = len(exist) + 1
	while f"group{idx}" in exist:
		idx += 1
	return f"group{idx}"


# Menus
def show_main_menu(handle: int, base_url: str, data: dict) -> None:
	new_item = xbmcgui.ListItem(label="+ New Group", offscreen=True)
	xbmcplugin.addDirectoryItem(
		handle=handle,
		url=build_url(base_url, action="create_group"),
		listitem=new_item,
		isFolder=False,
	)

	for gp in data["groups"]:
		gid = gp["id"]
		name = gp.get("name", gid)
		sort_mode = gp.get("sort", "linear")
		count = len(gp.get("items", []))
		label = f" {name} [{sort_mode}] - ({count} elements)"

		item = xbmcgui.ListItem(label=label, offscreen=True)
		item.addContextMenuItems([
			("Edit", f"RunPlugin({build_url(base_url, action='edit_group', gid=gid)})"),
			("Delete", f"RunPlugin({build_url(base_url, action='delete_group', gid=gid)})"),
		])

		xbmcplugin.addDirectoryItem(
			handle=handle,
			url=build_url(base_url, action="group_menu", gid=gid),
			listitem=item,
			isFolder=True,
		)

	safe_end_of_directory(handle, succeeded=True, cache_to_disc=False)


def show_group_menu(handle: int, base_url: str, gp: dict) -> None:
	gid = gp["id"]
	entries = [
		("open_widget", f"Display Widget ({gp.get('name', gid)})", True),
		("manage_items", f"Sources ({len(gp.get('items', []))}) : Add/Edit/Delete", True),
		("edit_group", "Edit Group (name/sort)", False),
		("delete_group", "Delete Group", False),
	]
	for action, label, is_folder in entries:
		item = xbmcgui.ListItem(label=label, offscreen=True)
		xbmcplugin.addDirectoryItem(
			handle=handle,
			url=build_url(base_url, action=action, gid=gid),
			listitem=item,
			isFolder=is_folder,
		)
	safe_end_of_directory(handle, succeeded=True, cache_to_disc=False)


def show_manage_items(handle: int, base_url: str, gp: dict) -> None:
	gid = gp["id"]
	items = gp.get("items", [])

	new_item = xbmcgui.ListItem(label="+ Add New Source", offscreen=True)
	xbmcplugin.addDirectoryItem(
		handle=handle,
		url=build_url(base_url, action="add_item", gid=gid),
		listitem=new_item,
		isFolder=False,
	)

	for idx, src in enumerate(items):
		item = xbmcgui.ListItem(label=f"{idx + 1}. {src}", offscreen=True)
		item.addContextMenuItems([
			("Move Up", f"RunPlugin({build_url(base_url, action='move_item', gid=gid, idx=str(idx), direction='up')})"),
			("Move Down", f"RunPlugin({build_url(base_url, action='move_item', gid=gid, idx=str(idx), direction='down')})"),
			("Delete", f"RunPlugin({build_url(base_url, action='delete_item', gid=gid, idx=str(idx))})"),
		])
		xbmcplugin.addDirectoryItem(
			handle=handle,
			url=build_url(base_url, action="edit_item", gid=gid, idx=str(idx)),
			listitem=item,
			isFolder=False,
		)

	safe_end_of_directory(handle, succeeded=True, cache_to_disc=False)


# Handle Actions (returns tuple: (handled, builtin_to_run))
def handle_action(action: str, params: dict[str, str], data: dict) -> tuple[bool, str | None]:
	dialog = xbmcgui.Dialog()
	gid = params.get("gid", "")

	if action == "create_group":
		name = dialog.input("Enter Group Name", type=xbmcgui.INPUT_ALPHANUM)
		if name and name.strip():
			data["groups"].append({
				"id": next_group_id(data["groups"]),
				"name": name.strip(),
				"sort": "linear",
				"items": [],
			})
			if save_data(data):
				return True, "Container.Refresh"
		return True, None

	gp = find_group(data, gid)
	if gid and not gp:
		return True, None

	if action == "edit_group" and gp:
		changed = False
		name = dialog.input("New Name", defaultt=gp.get("name", ""), type=xbmcgui.INPUT_ALPHANUM)
		if name and name.strip() and name.strip() != gp.get("name", ""):
			gp["name"] = name.strip()
			changed = True
		modes = ["linear", "random"]
		current_idx = 0 if gp.get("sort") == "linear" else 1
		chosen = dialog.select("Select Sort Mode", ["Linear (1 + 2 + ...)", "Random"], preselect=current_idx)
		if chosen in (0, 1) and modes[chosen] != gp.get("sort"):
			gp["sort"] = modes[chosen]
			changed = True
		if changed and save_data(data):
			return True, "Container.Refresh"
		return True, None

	if action == "edit_item" and gp:
		try:
			idx = int(params.get("idx", -1))
		except ValueError:
			idx = -1
		items = gp.get("items", [])
		if 0 <= idx < len(items):
			new_src = dialog.input("Edit Source Path or URL", defaultt=items[idx], type=xbmcgui.INPUT_ALPHANUM)
			if new_src and new_src.strip() and new_src.strip() != items[idx]:
				items[idx] = new_src.strip()
				if save_data(data):
					return True, "Container.Refresh"
		return True, None

	if action == "delete_group" and gp:
		if dialog.yesno("Confirm Deletion", f"Are you sure you want to delete group '{gp.get('name', gid)}'?"):
			data["groups"] = [g for g in data["groups"] if g["id"] != gid]
			if save_data(data):
				return True, f"Container.Update(plugin://{ADDON_ID}/,replace)"
		return True, None

	if action == "add_item" and gp:
		choice = dialog.select("Add Source", ["Manual Entry", "Browse Add-ons"])
		target = ""
		if choice == 0:
			target = dialog.input("Enter Source Path or URL", type=xbmcgui.INPUT_ALPHANUM)
		elif choice == 1:
			target = browse_plugin_path().strip()
		if target:
			gp.setdefault("items", []).append(target)
			if save_data(data):
				return True, "Container.Refresh"
		return True, None

	if action in ("item_actions", "move_item", "delete_item") and gp:
		items = gp.get("items", [])
		try:
			idx = int(params.get("idx", -1))
		except ValueError:
			idx = -1
		if idx < 0 or idx >= len(items):
			return True, None

		move_dir = params.get("direction", "")
		if action == "item_actions":
			act = dialog.select(items[idx], ["Move Up", "Move Down", "Delete"])
			if act == 0:
				action, move_dir = "move_item", "up"
			elif act == 1:
				action, move_dir = "move_item", "down"
			elif act == 2:
				action = "delete_item"
			else:
				return True, None

		if action == "move_item":
			if move_dir == "up" and idx > 0:
				items[idx - 1], items[idx] = items[idx], items[idx - 1]
				if save_data(data):
					return True, "Container.Refresh"
			elif move_dir == "down" and idx < len(items) - 1:
				items[idx + 1], items[idx] = items[idx], items[idx + 1]
				if save_data(data):
					return True, "Container.Refresh"
		elif action == "delete_item":
			if dialog.yesno("Confirm Deletion", f"Are you sure you want to delete '{items[idx]}'?"):
				items.pop(idx)
				if save_data(data):
					return True, "Container.Refresh"
		return True, None

	return False, None


def main() -> None:
	base_url = sys.argv[0]
	handle = int(sys.argv[1])
	params = get_params(sys.argv[2] if len(sys.argv) > 2 else "")
	action = params.get("action", "main")
	data = load_data()

	log(f"main start handle={handle} action={action} gid={params.get('gid', '')}")

	handled, builtin = handle_action(action, params, data)
	if handled:
		safe_end_of_directory(handle, succeeded=True, cache_to_disc=False)
		if builtin:
			xbmc.executebuiltin(builtin)
		log(f"main end action={action} handle={handle} builtin={builtin}")
		return

	if action == "group_menu":
		gp = find_group(data, params.get("gid", ""))
		if gp:
			show_group_menu(handle, base_url, gp)
		else:
			xbmcgui.Dialog().notification("Error", "Group not found", xbmcgui.NOTIFICATION_ERROR)
			safe_end_of_directory(handle, succeeded=False, cache_to_disc=False)
	elif action == "manage_items":
		gp = find_group(data, params.get("gid", ""))
		if gp:
			show_manage_items(handle, base_url, gp)
		else:
			xbmcgui.Dialog().notification("Error", "Group not found", xbmcgui.NOTIFICATION_ERROR)
			safe_end_of_directory(handle, succeeded=False, cache_to_disc=False)
	elif action == "open_widget":
		gp = find_group(data, params.get("gid", ""))
		if gp:
			open_widget(handle, gp)
		else:
			xbmcgui.Dialog().notification("Error", "Group not found", xbmcgui.NOTIFICATION_ERROR)
			safe_end_of_directory(handle, succeeded=False, cache_to_disc=False)
	else:
		show_main_menu(handle, base_url, data)

	log(f"main end view={action} handle={handle}")


if __name__ == "__main__":
	main()