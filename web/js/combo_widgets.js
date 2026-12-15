/**
 * ComfyUI-PixlStash — frontend extension
 *
 * Design
 * ──────
 * The Project / Set / Character pickers are declared on the Python side as
 * standard COMBO inputs with a placeholder value.  After each node is
 * created, we replace `widget.options.values` with a getter that returns a
 * cached list fetched from the PixlStash server.  This way ComfyUI's stock
 * combo widget handles all the UI (search popup, theming, sizing) and we
 * only worry about data.
 *
 * Saved values use the format `"<name> #<id>"` so the human-readable name
 * is shown in the dropdown and the numeric ID can be recovered server-side
 * by a simple regex (see ``nodes/*_loader.py``).
 */

import { app } from "../../scripts/app.js";
import { openPicker, updateNodePreviews } from "./picker.js";
import {
    collapseStacks, fetchFaceUrl, nameOf, offerable, openAdapterPicker, personOf,
    shelfRecordFor, triggerText,
} from "./adapter_picker.js";
import { paintMark } from "./model_mark.js";
import { ROWS, readRows, rowField, withPicks, writeRows } from "./adapter_rows.js";
import { el, fitLabel } from "./modal_dom.js";
import { TOKEN_FIX, linkedWorkflow } from "./workflow_link.js";

// ---------------------------------------------------------------------------
// Setting IDs
// ---------------------------------------------------------------------------

const S_URL   = "PixlStash.ServerURL";
const S_TOKEN = "PixlStash.APIToken";
const S_SSL   = "PixlStash.VerifySSL";

// Widget height helper (falls back gracefully if LiteGraph isn't loaded yet)
// ---------------------------------------------------------------------------
// Version checking
// ---------------------------------------------------------------------------

/** Minimum required PixlStash server version per node type. */
const NODE_MIN_VERSION = {
    "PixlStashLocationLoader": "2.1.0",
    "PixlStashWardrobeLoader": "2.1.0",
    "PixlStashPropLoader": "2.1.0",
    "PixlStashCastLoader": "2.1.0",

    "PixlStashProjectLoader":   "1.2.0",
    "PixlStashCharacterLoader": "1.2.0",
    "PixlStashSetLoader":       "1.2.0",
    // Its picker's Everything count (GET /pictures/count): 1.3.0.
    "PixlStashPictureLoader":   "1.3.0",
    "PixlStashPictureSaver":    "1.2.0",
    "PixlStashVideoSaver":      "1.2.0",
    "PixlStashSemanticSearch":  "1.2.0",
    "PixlStashLikenessSearch":  "1.4.0",
    "PixlStashFaceLikenessGate": "1.6.0",
    "PixlStashPictureLikenessGate": "1.4.0",
    // The model shelf (GET /adapters, GET /model-icons) first ships in 1.10.0.
    "PixlStashAdapterLoader":    "1.10.0",
    // Its people view asks who fits the workflow the canvas was opened from
    // (GET /workflows/{id}/people): 1.12.0.
    "PixlStashMultiAdapterLoader": "1.12.0",
    "PixlStashCheckpointLoader": "1.10.0",
    "PixlStashVAELoader":        "1.10.0",
    "PixlStashCLIPLoader":       "1.10.0",
    // The shelf's `controlnet` kind (GET /adapters?file_kind=controlnet): 1.12.0.
    "PixlStashControlNetLoader": "1.12.0",
    // The shelf's `upscaler` kind and its `.pth` files: 1.12.0.
    "PixlStashUpscaleModelLoader": "1.12.0",
    // Hand-made workflow sets (GET /models/workflow-sets → hand_made): 1.12.0.
    "PixlStashWorkflowSetLoader": "1.12.0",
};

// Cache: serverUrl → { state: "checking"|"resolved"|"error", version: string|null }
const _versionCache = new Map();

/** Strip pre-release suffixes and return [major, minor, patch]. */
function _parseBaseVersion(str) {
    const m = (str ?? "").match(/^(\d+)\.(\d+)\.(\d+)/);
    return m ? [+m[1], +m[2], +m[3]] : null;
}

/**
 * Returns true when serverVer ≥ requiredVer (comparing only major.minor.patch).
 * Dev / RC tags on serverVer are stripped, treating them as the base release.
 * e.g. "1.4.0.dev2" and "1.4.0rc1" both satisfy a "1.4.0" requirement.
 */
function _versionSatisfies(serverVer, requiredVer) {
    const sv = _parseBaseVersion(serverVer);
    const rv = _parseBaseVersion(requiredVer);
    if (!sv || !rv) return true; // unparseable → don't block
    for (let i = 0; i < 3; i++) {
        if (sv[i] > rv[i]) return true;
        if (sv[i] < rv[i]) return false;
    }
    return true; // equal
}

async function _fetchPixlStashVersion(creds) {
    const params = new URLSearchParams({
        url:        creds.url,
        verify_ssl: creds.verifySsl ? "true" : "false",
    });
    const resp = await fetch(`/pixlstash/version?${params}`, {
        headers: { "Authorization": `Bearer ${creds.token}` },
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    // Accept both {"version":"1.4.0"} and plain "1.4.0"
    const version = typeof data === "string" ? data : (data.version ?? null);
    // Sanity-check: must start with digits (semver), not HTML or an error string.
    if (!version || !/^\d+\.\d+/.test(version)) throw new Error(`Unexpected version: ${String(version).slice(0, 40)}`);
    return version;
}

/**
 * Return the current version-compatibility state for a node type.
 * Triggers an async fetch on the first call per server URL; subsequent calls
 * return the cached result.  `onRedraw` is called once when the fetch resolves
 * so callers can trigger a canvas refresh.
 *
 * While checking or on error, returns { ok: true } (don't block normal UI).
 */
function _getVersionState(nodeTypeName, onRedraw) {
    const required = NODE_MIN_VERSION[nodeTypeName];
    if (!required) return { ok: true };

    const creds = getSettingsCredentials();
    if (!creds.url || !creds.token) return { ok: true }; // no credentials → don't block

    const key = creds.url;
    if (!_versionCache.has(key)) {
        _versionCache.set(key, { state: "checking", version: null });
        _fetchPixlStashVersion(creds)
            .then(version => {
                _versionCache.set(key, { state: "resolved", version });
                onRedraw?.();
            })
            .catch(() => {
                _versionCache.set(key, { state: "error", version: null });
            });
    }

    const entry = _versionCache.get(key);
    if (entry.state !== "resolved") return { ok: true }; // still fetching or error

    return {
        ok:       _versionSatisfies(entry.version, required),
        required,
        found:    entry.version,
    };
}

/**
 * Draw a "version too old" banner covering the node body.
 * Returns true if the banner was drawn (node is incompatible), false otherwise.
 * Coordinates are in LiteGraph node-local space (origin = body top-left).
 */
function _drawVersionBanner(ctx, node, nodeTypeName) {
    const vs = _getVersionState(nodeTypeName, () => {
        node.setDirtyCanvas?.(true, true);
        app.graph?.setDirtyCanvas?.(true, true);
    });
    if (vs.ok) return false;

    const W = node.size[0];
    const H = node.size[1];

    ctx.save();
    ctx.fillStyle = "#5c0000";
    ctx.beginPath();
    ctx.roundRect(0, 0, W, H, 4);
    ctx.fill();

    ctx.fillStyle    = "#ffbbbb";
    ctx.font         = "bold 11px Arial";
    ctx.textAlign    = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(`PixlStash ${vs.required} required`, W / 2, H / 2 - 9);
    ctx.fillText(`but ${vs.found ?? "unknown"} found`,  W / 2, H / 2 + 9);

    ctx.restore();
    return true;
}

/**
 * Draw a small "hostname  vX.Y.Z" label in the bottom-right corner of the node.
 * Only shown when the server version has been successfully resolved.
 * Skip drawing when the incompatibility banner already covers the node.
 */
function _drawServerInfo(ctx, node, nodeTypeName) {
    // Piggy-back on _getVersionState to trigger the async fetch if not yet done.
    const creds = getSettingsCredentials();
    if (!creds.url) return;

    const entry = _versionCache.get(creds.url);
    if (!entry || entry.state !== "resolved" || !entry.version) return;

    let hostname;
    try { hostname = new URL(creds.url).hostname; }
    catch { hostname = creds.url; }

    const text = `${hostname}  v${entry.version}`;
    const W = node.size[0];
    const H = node.size[1];
    const PAD = 4;

    ctx.save();
    ctx.font         = "9px Arial";
    ctx.fillStyle    = "rgba(255,255,255,0.35)";
    ctx.textAlign    = "right";
    ctx.textBaseline = "bottom";
    ctx.fillText(text, W - PAD, H - PAD);
    ctx.restore();
}

// ---------------------------------------------------------------------------
// Credential helper — reads from ComfyUI Settings at call time
// ---------------------------------------------------------------------------

function getSettingsCredentials() {
    return {
        url:       (app.ui.settings.getSettingValue(S_URL,   "") ?? "").trim(),
        token:     (app.ui.settings.getSettingValue(S_TOKEN, "") ?? "").trim(),
        verifySsl:  app.ui.settings.getSettingValue(S_SSL,   true) ?? true,
    };
}

/**
 * Extract the numeric ID from a `"<name> #<id>"` combo selection,
 * or return "" for the placeholder / "— None —" sentinels.
 */
function extractId(value) {
    const m = String(value ?? "").match(/#(\d+)\s*$/);
    return m ? m[1] : "";
}

/**
 * Follow the link on `inputName` to the origin node and read the widget
 * value for that output slot, returning the numeric ID portion only.
 */
function getWiredValue(node, inputName, seen = new Set()) {
    const slotIdx = node.inputs?.findIndex(i => i.name === inputName);
    if (slotIdx == null || slotIdx < 0 || seen.has(node)) return "";
    seen.add(node);

    const linkId = node.inputs[slotIdx].link;
    if (linkId == null) return "";

    const link = app.graph.links[linkId];
    if (!link) return "";

    const origin = app.graph.getNodeById(link.origin_id);
    if (!origin) return "";

    const outputName = origin.outputs?.[link.origin_slot]?.name;
    const studio = origin.studioOutput?.(outputName);
    if (studio !== undefined) return studio;
    const w = origin.widgets?.find(w => w.name === outputName);
    if (w) return extractId(w.value);
    // Loaders pass their wired project through to the matching output.
    return getWiredValue(origin, outputName, seen);
}

/**
 * Find the project_id selected in an upstream Project Loader.
 * Checks for an explicit project_id wire into this node.
 */
function findUpstreamProjectId(node) {
    return getWiredValue(node, "pixlstash_project");
}

// ---------------------------------------------------------------------------
// Proxy call helper
// ---------------------------------------------------------------------------

async function proxyFetch(path, credentials, extraParams = {}) {
    const { url, token, verifySsl } = credentials;
    if (!url || !token) {
        throw new Error(`No PixlStash URL or API token is set. ${TOKEN_FIX}`);
    }
    const params = new URLSearchParams({
        url,
        verify_ssl: verifySsl ? "true" : "false",
        ...extraParams,
    });
    const resp = await fetch(`${path}?${params}`, {
        headers: { "Authorization": `Bearer ${token}` },
    });
    if (!resp.ok) {
        const body = await resp.json().catch(() => ({}));
        throw new Error(body.error || `HTTP ${resp.status}`);
    }
    return resp.json();
}

// ---------------------------------------------------------------------------
// Combo value format helpers
// ---------------------------------------------------------------------------
//
// Selected values are stored as `"<name> #<id>"` so the human-readable name
// stays visible while Python can extract the ID server-side.

const NONE_LABEL    = "— None —";
const LOADING_LABEL = "(loading…)";

const fmt = (id, name) => `${name ?? id} #${id}`;

/**
 * A real adapter algorithm (`lora`, `lokr`, …) or "" for no filter.
 *
 * Matched by shape rather than against a copy of the Python "— Any —"
 * sentinel: a duplicated unicode literal in two languages is a drift bug
 * waiting to happen, and if it ever drifted the sentinel would be forwarded
 * upstream as a filter value and the grid would come back empty with nothing
 * to explain it.
 */
function adapterKindFilter(value) {
    const v = String(value ?? "").trim();
    return /^[a-z]+$/.test(v) ? v : "";
}

/** False for the placeholder / sentinel / error strings a dynamic combo shows. */
function isRealComboValue(value) {
    const v = String(value ?? "").trim();
    return !!v && v !== NONE_LABEL && v !== LOADING_LABEL && !v.startsWith("⚠");
}

// ---------------------------------------------------------------------------
// Fetch functions for each picker type — return arrays of formatted strings
// ---------------------------------------------------------------------------

async function fetchProjectOptions() {
    const data = await proxyFetch("/pixlstash/projects", getSettingsCredentials());
    return [NONE_LABEL, ...data.map(p => fmt(p.id, p.name))];
}

async function fetchSetOptions(projectId) {
    const extra = projectId ? { project_id: projectId } : {};
    const data  = await proxyFetch("/pixlstash/picture_sets", getSettingsCredentials(), extra);
    return [
        NONE_LABEL,
        ...data
            .filter(s => !s.reference_character)
            .map(s => fmt(s.id, `${s.name ?? s.id} (${s.picture_count ?? "?"})`)),
    ];
}

async function fetchCharacterOptions(projectId) {
    const extra = projectId ? { project_id: projectId } : {};
    const data  = await proxyFetch("/pixlstash/characters", getSettingsCredentials(), extra);
    return [NONE_LABEL, ...data.map(c => fmt(c.id, c.name))];
}

/**
 * The owner's hand-made workflow sets. An unnamed set is called after its
 * checkpoint, which is what the shelf's own set grid leads with.
 */
async function fetchWorkflowSetOptions() {
    const data = await proxyFetch("/pixlstash/workflow_sets", getSettingsCredentials());
    return [
        NONE_LABEL,
        ...(data?.hand_made ?? []).map(s => {
            const ckpt = (s.members ?? []).find(m => m.slot === "checkpoint");
            // Listed, not hidden: the set still narrows an Adapter Loader.
            const name = s.name || ckpt?.name || "Unnamed set";
            return fmt(s.id, s.incomplete ? `${name} (no checkpoint)` : name);
        }),
    ];
}

/**
 * The base-model families across the shelf's adapters, as a person calls
 * them ("Krea 2" for Krea 2, Raw and Turbo alike).
 *
 * Labels, not `"<name> #<id>"`: the server's `base_model_family` filter takes
 * the label, so what is shown is what is sent.
 *
 * ponytail: `GET /adapters` is unpaginated and the shelf has no facet
 * endpoint, so deriving this list costs one whole-shelf fetch (records,
 * locations and attachments included) the first time a node draws. It is
 * cached for the session. If the shelf grows past a few thousand rows, that
 * wants a `GET /adapters/facets` on the server rather than a fix here.
 */
async function fetchBaseModelOptions() {
    const data = await proxyFetch("/pixlstash/adapters", getSettingsCredentials(), {
        file_kind: "adapter",
    });
    const names = [...new Set(offerable(data?.adapters ?? []).map(a => a.base_model_family_label).filter(Boolean))];
    names.sort((a, b) => a.localeCompare(b));
    return [NONE_LABEL, ...names];
}

// ---------------------------------------------------------------------------
// Cache + dynamic options binding
// ---------------------------------------------------------------------------
//
// One cache per (kind, projectId) tuple.  An entry has `items` (the list
// returned to the combo widget) and `state` ('loading' | 'ready' | 'error').
// The first read of `widget.options.values` kicks off the fetch; subsequent
// reads return whatever is cached so the combobox can render synchronously.

const _optsCache = new Map();

function _cacheKey(kind, projectId) {
    return `${kind}|${projectId ?? ""}`;
}

function _kickOffFetch(kind, projectId, node, widget) {
    const key = _cacheKey(kind, projectId);
    const entry = { items: [LOADING_LABEL], state: "loading" };
    _optsCache.set(key, entry);

    const fetcher =
        kind === "projects"    ? fetchProjectOptions()
      : kind === "sets"        ? fetchSetOptions(projectId)
      : kind === "base_models" ? fetchBaseModelOptions()
      : kind === "workflow_sets" ? fetchWorkflowSetOptions()
      : /* characters */         fetchCharacterOptions(projectId);

    fetcher
        .then(items => {
            entry.items = items;
            entry.state = "ready";
            node.setDirtyCanvas?.(true, true);
        })
        .catch(err => {
            entry.items = [`⚠ ${err.message}`];
            entry.state = "error";
            node.setDirtyCanvas?.(true, true);
        });
}

/** Drop all cached entries for a kind so the next read re-fetches. */
function _invalidateKind(kind) {
    for (const k of [..._optsCache.keys()]) {
        if (k.startsWith(`${kind}|`)) _optsCache.delete(k);
    }
}

/**
 * Drop every cached dropdown, the cached server version, and what was looked
 * up about the people on a Multi Adapter Loader's rows.
 *
 * Called when the connection settings change. Without this, a failed fetch is
 * cached for the life of the page: drop a node before configuring a token and
 * every dropdown stays stuck on "⚠ No PixlStash URL or API token is set…" even after
 * you configure one, which reads as the node being broken.
 */
function _invalidateAll() {
    _optsCache.clear();
    studioCache.clear();
    _versionCache.clear();
    _rowLookups.clear();
    app.graph?.setDirtyCanvas?.(true, true);
}

/**
 * Replace `widget.options.values` with a getter returning cached items.
 * `getProjectId` is called on each read so the set/character lists track
 * the current upstream project selection.
 */
function bindDynamicValues(node, widget, kind, getProjectId) {
    Object.defineProperty(widget.options, "values", {
        configurable: true,
        get() {
            const pid = getProjectId();
            const key = _cacheKey(kind, pid);
            let entry = _optsCache.get(key);
            if (!entry) {
                _kickOffFetch(kind, pid, node, widget);
                entry = _optsCache.get(key);
            }
            // The node is declared with "(loading…)" as its only value, so
            // that is what a fresh node holds. Nothing else moves it once the
            // list arrives: follow the list's head to "— None —" (or a real
            // value) until one is picked. An error line stays in the list and
            // never becomes the value, which is saved and sent with a run.
            // Done here rather than when the fetch lands because the cache is
            // shared and only the node that started the fetch would hear of it.
            const head = entry.items[0];
            if ((head === NONE_LABEL || isRealComboValue(head))
                && !isRealComboValue(widget.value) && widget.value !== NONE_LABEL) {
                widget.value = head;
                node.setDirtyCanvas?.(true, false);
            }
            // Make sure the currently-selected value is in the list so the
            // combo widget displays it even after a workflow reload (before
            // the fetch finishes the cache may not contain it yet).
            const v = widget.value;
            if (v && v !== LOADING_LABEL && !entry.items.includes(v)) {
                return [v, ...entry.items];
            }
            return entry.items;
        },
        set() { /* ignore writes — list is owned by the cache */ },
    });
}

const STUDIO_LISTS = {
    PixlStashLocationLoader: "locations",
    PixlStashWardrobeLoader: "outfits",
    PixlStashPropLoader: "props",
    PixlStashCastLoader: "cast",
};

function studioAngles(item) {
    if (item.kind === "cast") {
        return [
            ...item.headshot_ids.map((id, i) => fmt(id, `Headshot ${i + 1}`)),
            ...item.body_ids.map((id, i) => fmt(id, `Body ${i + 1}`)),
        ];
    }
    const labels = item.kind === "location"
        ? ["Front", "Reverse", "Left", "Right"]
        : ["Front", "¾", "Side", "Back"];
    return item.picture_ids.map((id, i) => fmt(id, labels[i] ?? `Angle ${i + 1}`));
}

// All four pickers share one overview per project. Resolve the current card
// on each read so a late response cannot populate another project's angles.
const studioCache = new Map();

function bindStudio(node, list) {
    const item = node.widgets.find(w => w.name === "studio_item");
    const angle = node.widgets.find(w => w.name === "angle");
    const project = () => findUpstreamProjectId(node);
    let lastRows, labels, cards;
    function choices(widget) {
        const pid = project();
        let entry = studioCache.get(pid);
        if (!entry) {
            entry = { message: LOADING_LABEL };
            studioCache.set(pid, entry);
            const params = { stills_only: "true" };
            if (pid) params.project_id = pid;
            proxyFetch("/pixlstash/studio/overview", getSettingsCredentials(), params)
                .then(data => { entry.data = data; })
                .catch(err => { entry.message = `⚠ ${err.message}`; })
                .finally(() => node.setDirtyCanvas(true, true));
        }
        if (!entry.data) {
            return extractId(widget.value) ? [widget.value, entry.message] : [entry.message];
        }
        const rows = entry.data[list];
        // ComfyUI reads these lists on every draw. Index the cards once.
        if (rows !== lastRows) {
            lastRows = rows;
            cards = new Map(rows.map(row => [String(row.id), row]));
            labels = [NONE_LABEL, ...rows.map(row => fmt(row.id, row.name))];
        }
        const selected = cards.get(extractId(item.value));
        const options = widget === item ? labels
            : [NONE_LABEL, ...(selected ? studioAngles(selected) : [])];
        // Keep a saved pick through renames and reordering. Never silently
        // substitute another picture if the selected one has disappeared.
        const id = extractId(widget.value);
        const value = widget === item
            ? (selected ? fmt(selected.id, selected.name) : NONE_LABEL)
            : options.find(label => extractId(label) === id) ?? NONE_LABEL;
        if (widget.value !== value) widget.value = value;
        return options;
    }
    for (const widget of [item, angle]) {
        Object.defineProperty(widget.options, "values", {
            configurable: true,
            get: () => choices(widget),
            set() {},
        });
    }
    // Downstream pickers read this node's outputs from the selected card,
    // as load_studio returns them: the wearer is an outfit's character.
    node.studioOutput = name => {
        const id = extractId(item.value);
        if (name === "pixlstash_set") return list === "cast" ? "" : id;
        if (name !== "pixlstash_character") return undefined;
        if (list === "cast") return id;
        if (list !== "outfits" || !id) return "";
        const card = studioCache.get(project())?.data?.outfits
            ?.find(row => String(row.id) === id);
        return card?.character_id ? String(card.character_id) : "";
    };
    const previous = item.callback;
    item.callback = (...args) => {
        previous?.(...args);
        angle.value = NONE_LABEL;
        node.setDirtyCanvas(true, true);
    };
    node.addWidget("button", "Refresh Studio", null, () => {
        studioCache.delete(project());
        node.setDirtyCanvas(true, true);
    }, { serialize: false });
}

/**
 * Reset all PixlStash combo widgets on downstream nodes to “— None —”
 * and invalidate the sets/characters caches so they re-fetch with the
 * new project filter.
 */
function resetDownstreamFilters(node) {
    studioCache.clear();
    _invalidateKind("sets");
    _invalidateKind("characters");

    const visited = new Set();
    const walk = (n) => {
        if (visited.has(n.id)) return;
        visited.add(n.id);
        for (const output of n.outputs ?? []) {
            for (const linkId of output.links ?? []) {
                const link = app.graph.links[linkId];
                if (!link) continue;
                const target = app.graph.getNodeById(link.target_id);
                if (!target) continue;
                let dirty = false;
                for (const w of target.widgets ?? []) {
                    if (w.name === "pixlstash_set" || w.name === "pixlstash_character"
                        || (STUDIO_LISTS[target.comfyClass] && ["studio_item", "angle"].includes(w.name))) {
                        w.value = NONE_LABEL;
                        dirty = true;
                    }
                }
                if (dirty) target.setDirtyCanvas(true, true);
                walk(target);
            }
        }
    };
    walk(node);
}

// ---------------------------------------------------------------------------
// The loaded model's readable name, kept in the saved workflow
// ---------------------------------------------------------------------------
//
// A shelf loader's widget holds an id or a digest, which names nothing once the
// shelf row behind it is merged, forgotten or deleted. So whenever a loader
// knows its file — on a pick, and when the label resolves on load — it writes
// the file's readable identity into `node.properties.pixlstash_models`:
//
//     [{ input, kind, id, sha256, filename, display_name }, …]
//
// `input` is the widget the entry describes (the CLIP Loader has two, and a
// Workflow Set Loader writes one entry per file in its set); `kind` is the
// lock's (`checkpoint` / `vae` / `clip` / `adapter`). Metadata only: nothing
// loads by it, and `properties` never reach the API `prompt`, so a rename
// cannot change what runs or PixlStash's structural hash of it. It is part of
// the editor document, though: a workflow saved before this existed is marked
// modified the first time it opens and records its names. The run's lock
// carries the same names for runs that have no editor graph (nodes/lock.py).

const MODELS_PROPERTY = "pixlstash_models";

/** One `pixlstash_models` entry, out of a shelf record or a workflow-set member. */
function modelEntry(input, kind, record) {
    const text = (v) => (typeof v === "string" && v.trim()) || null;
    return {
        input,
        kind,
        id:           record?.id ?? null,
        sha256:       text(record?.sha256)?.toLowerCase() ?? null,
        filename:     text(record?.filename),
        display_name: text(record?.display_name),
    };
}

/** The node's entries, or `[]` for anything a hand edit left that is not a list. */
function recordedModels(node) {
    const list = node.properties?.[MODELS_PROPERTY];
    return Array.isArray(list) ? list : [];
}

/**
 * Replace what `node` records for `input` with `entries` (`[]` forgets it).
 *
 * Written only on a real change: an async write after load that changed nothing
 * would still have ComfyUI mark the freshly opened workflow as modified.
 */
function rememberModels(node, input, entries) {
    node.properties ??= {};
    const before = recordedModels(node);
    // In place, not re-appended: the CLIP Loader's two lookups land in either
    // order, and moving whichever came back last would reorder an unchanged
    // list and mark the workflow modified for nothing.
    const at = before.findIndex(e => e?.input === input);
    const rest = before.filter(e => e?.input !== input);
    const after = at < 0
        ? [...rest, ...entries]
        : [...rest.slice(0, at), ...entries, ...rest.slice(at)];
    if (JSON.stringify(after) === JSON.stringify(node.properties[MODELS_PROPERTY])) return;
    if (after.length) node.properties[MODELS_PROPERTY] = after;
    else delete node.properties[MODELS_PROPERTY];
    node.setDirtyCanvas?.(true, true);
}

/**
 * Keep `input`'s entry only while it still describes the widget's value.
 *
 * The lookup failing is the case this whole property exists for — the row is
 * gone and the saved name is all that is left — so a failed lookup keeps an
 * entry. One describing some *other* file, though (the value was changed
 * without the Browse button), would name the wrong model, and goes.
 */
function forgetStaleModel(node, input, kind, value) {
    const entry = recordedModels(node).find(e => e?.input === input);
    if (!entry) return;
    const v = String(value ?? "").trim().toLowerCase();
    const matches = kind === "checkpoint" ? String(entry.id) === v : entry.sha256 === v;
    if (!matches) rememberModels(node, input, []);
}

/** The lock's kind for a shelf `fileKind` — the two differ for text encoders only. */
const lockKind = (fileKind) => (fileKind === "text_encoder" ? "clip" : fileKind);

/**
 * The Workflow Set Loader's files, recorded the same way.
 *
 * The set's own name is already in its combo value; what is not is which
 * checkpoint, encoders and VAE it held — and a set's members change on the
 * shelf. These are the files the node loads — the first checkpoint, every
 * encoder, the first VAE (nodes/workflow_set_loader.py) — not its LoRAs or
 * `other` files.
 * Left alone if the set cannot be read: the names saved last time are the
 * only ones there are.
 */
async function rememberWorkflowSetModels(node, widget) {
    const input = widget.name;
    const setId = extractId(widget.value);
    if (!setId) {
        rememberModels(node, input, []);
        return;
    }
    const creds = getSettingsCredentials();
    if (!creds.url || !creds.token) return;
    let set;
    try {
        const data = await proxyFetch("/pixlstash/workflow_sets", creds);
        set = (data?.hand_made ?? []).find(s => String(s.id) === setId);
    } catch {
        return;
    }
    // Picked something else while this was in flight.
    if (!set || extractId(widget.value) !== setId) return;
    const members = (set.members ?? []).filter(Boolean);
    const inSlot = (slot) => members.filter(m => m.slot === slot);
    const loaded = [
        ...inSlot("checkpoint").slice(0, 1).map(m => ["checkpoint", m]),
        ...inSlot("text_encoder").map(m => ["clip", m]),
        ...inSlot("vae").slice(0, 1).map(m => ["vae", m]),
    ];
    rememberModels(node, input, loaded.map(([kind, m]) => modelEntry(input, kind, {
        ...m,
        // A member's `name` is the shelf's display name, else its filename
        // (else the owner's label, for a member gone off the shelf).
        display_name: m.name !== m.filename ? m.name : null,
    })));
}

// ---------------------------------------------------------------------------
// Extension
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// The picked file's face
// ---------------------------------------------------------------------------
//
// Two treatments for the loaders that hold one file each (the Multi Adapter
// Loader draws a row per file instead — see `addAdapterRows` further down),
// both via `node.addDOMWidget` rather than `node.imgs`:
// ComfyUI's own per-node image preview is a canvas-only widget whose
// `computeLayoutSize()` hard-codes a 220px floor on the node — baked into
// ComfyUI core, not something a caller can shrink — which is what made a
// shelf loader balloon the moment a face was picked. A DOM widget's floor is
// ours to set instead.
//
// The Adapter (LoRA) Loader — the one loader where seeing the face is the
// point of picking — gets a real, resizable thumbnail in its own row below
// the button (`addShelfFaceWidget`/`addShelfBrowseButton`). The others (VAE,
// CLIP, Checkpoint) only need to say "this is the file", so they get a fixed
// little favicon sharing the button's own row (`addShelfBrowseButtonInline`)
// — a native LiteGraph button widget always claims a full-width row of its
// own, so putting an icon beside one instead of below it means building the
// row ourselves.
const SHELF_ICON_SIZE = 24;  // inline favicon: fixed, both edges
const THUMB_MIN_SIDE  = 48;  // Adapter Loader: floor a user can shrink to
const THUMB_MAX_SIDE  = 220; // Adapter Loader: ceiling when there's room

/**
 * Run `sync` when `node` is drawn and `read()` is no longer what `sync` last
 * drew; returns the function that records what was drawn.
 *
 * A shelf loader's state is a hidden widget, and not everything that writes
 * one says so: ComfyUI's API loader sets the values of nodes it has already
 * made, and an opened workflow's values are written over its layout
 * (`writeValues`), neither through `onConfigure`. Whether a later reload of
 * the graph came along to fix the label depended on how the workflow was
 * opened, so a loader read "Browse checkpoints…" over a checkpoint it held,
 * sometimes. Following the value on draw covers every writer.
 */
function followOnDraw(node, read, sync) {
    let drawn;
    const prev = node.onDrawForeground;
    node.onDrawForeground = function (ctx) {
        prev?.call(this, ctx);
        if (read() !== drawn) sync();
    };
    return () => { drawn = read(); };
}

/**
 * A DOM widget as wide as its node, whatever ComfyUI's side panel did to it.
 *
 * The panel has no component for a "custom" widget, so it draws one on a
 * canvas of its own and sets the widget's `width` to the panel's while it is
 * at it. Nothing puts that back, and the canvas lays a DOM widget out at its
 * `width` before its node's — so selecting the node left these rows and
 * buttons stretched far past its edge. A widget here has no width but the
 * node's: the panel's write goes nowhere. A copy promoted onto a subgraph
 * node is built fresh, so it is pinned the same way.
 */
function addShelfDOMWidget(node, name, element) {
    return pinNodeWidth(node.addDOMWidget(name, "custom", element, { serialize: false, hideOnZoom: false }));
}

function pinNodeWidth(widget) {
    Object.defineProperty(widget, "width", { get: () => undefined, set: () => {}, configurable: true });
    const copy = widget.createCopyForNode;
    if (copy) widget.createCopyForNode = function (...args) { return pinNodeWidth(copy.apply(this, args)); };
    return widget;
}

/**
 * One DOM widget for the Adapter Loader's picked-file thumbnail: the file's
 * picture, or the tile PixlStash draws for it when it has none, as a square
 * as large as the widget allows.
 */
function addShelfFaceWidget(node, name) {
    const box = document.createElement("div");
    box.style.cssText = "position:relative; display:flex; align-items:center; justify-content:center; width:100%; height:100%; min-height:"
        + THUMB_MIN_SIDE + "px;";
    const img = document.createElement("img");
    img.style.cssText = "max-width:100%; max-height:100%; object-fit:contain; border-radius:3px; display:none;";
    // A picture the browser cannot decode leaves the mark under it showing.
    // Only when the CURRENT `src` is the one that broke (complete, no pixels):
    // an error queued for a picture since replaced, or one after `src` was
    // removed to clear the square, says nothing about what is shown now.
    img.addEventListener("error", () => {
        if (!img.getAttribute("src") || !img.complete || img.naturalWidth) return;
        img.style.display = "none";
        if (mark.childNodes.length) markArea.style.display = "flex";
    });
    // The mark is the largest square that fits, measured off an overlay of its
    // own: size containment on `box` would stop the picture sizing it.
    const markArea = document.createElement("div");
    markArea.style.cssText = "position:absolute; inset:0; container-type:size; display:none; "
        + "align-items:center; justify-content:center; pointer-events:none;";
    const mark = document.createElement("div");
    mark.style.cssText = "width:min(100cqw,100cqh); height:min(100cqw,100cqh); border-radius:3px; display:flex; "
        + "align-items:center; justify-content:center; font-weight:700;";
    markArea.appendChild(mark);
    box.append(img, markArea);

    const widget = addShelfDOMWidget(node, name, box);
    widget.computeLayoutSize = () => ({ minHeight: THUMB_MIN_SIDE, maxHeight: THUMB_MAX_SIDE, minWidth: THUMB_MIN_SIDE });

    let currentUrl = null;
    widget.onRemove = () => { if (currentUrl) URL.revokeObjectURL(currentUrl); };

    return {
        /**
         * The file's mark, and no picture. `null` clears the square — a
         * picture of the file a node used to hold is worse than none.
         */
        setRecord(record) {
            this.setUrl(null);
            // As large as the square allows, inside it: the widget clips.
            if (record) paintMark(mark, record, { tab: "max(15px, calc(min(100cqw, 100cqh) * 0.2))", inside: true, named: true });
            markArea.style.display = record ? "flex" : "none";
        },
        /** The file's own picture, over its mark. */
        setUrl(url) {
            if (currentUrl) URL.revokeObjectURL(currentUrl);
            currentUrl = url;
            if (url) img.src = url;
            else img.removeAttribute("src");
            img.style.display = url ? "" : "none";
            if (url) markArea.style.display = "none";
            node.setDirtyCanvas?.(true, true);
        },
    };
}

/**
 * Hide a hash/id widget and drive it from the shelf Browse modal, via a
 * native button with a real thumbnail in its own row below.
 *
 * The widget's value is the whole of a shelf loader's serialised state, so the
 * button's label and the thumbnail below it are the whole of its visible
 * state: the picked file's name and face after a pick, and the raw value's
 * first characters after a workflow reload until the lookup that turns a hash
 * back into a record comes back (the canvas is not blocked on it).
 *
 * Adapter (LoRA) Loader only — see the other two loader-setup functions below
 * for the small-favicon treatment the rest of the shelf loaders get.
 *
 * @param {Object}   node        the LiteGraph node
 * @param {Object}   valueWidget the hidden widget the modal writes
 * @param {Object}   opts        { fileKind, browse, picked, filters? }
 */
function addShelfBrowseButton(node, valueWidget, opts) {
    const { fileKind, browse, picked, filters = () => ({}) } = opts;
    const remember = (record) => rememberModels(node, valueWidget.name, record
        ? [modelEntry(valueWidget.name, lockKind(fileKind), record)]
        : []);

    valueWidget.hidden = true;
    valueWidget.computeSize = () => [0, -4];

    let browseBtn;
    // The label the button *means*, kept whole: what it draws is this cut to
    // the node's current width, and a node can be widened again.
    let fullLabel = browse;
    const render = () => {
        if (!browseBtn) return;
        // The widget's own width, less the padding the arrows and the button's
        // rounded ends need. LiteGraph's margin is per side.
        const margin = globalThis.LiteGraph?.NODE_WIDGET_MARGIN ?? 15;
        const shown = fitLabel(fullLabel, (node.size?.[0] ?? 200) - 2 * margin - 20);
        // `name` for the canvas widget, `label` for the newer frontend —
        // whichever this ComfyUI renders.
        browseBtn.name  = shown;
        browseBtn.label = shown;
        node.setDirtyCanvas?.(true, true);
    };
    // Before anything that labels: `setLabel` records what it drew.
    const drawn = followOnDraw(node, () => String(valueWidget.value ?? "").trim(), () => labelFromValue());
    const setLabel = (text) => {
        fullLabel = text ? `${picked}: ${text}` : browse;
        drawn();
        render();
    };

    // Re-cut on resize: the label is right for one width only, and dragging a
    // node narrower is exactly when this matters.
    const prevResize = node.onResize;
    node.onResize = function (size) {
        prevResize?.call(this, size);
        render();
    };

    // Declared now, built once the button exists below — so the thumbnail
    // lands right after it in the node's widget list rather than above it.
    let faceWidget;

    const showFace = (record) => {
        faceWidget.setRecord(record);

        const creds = getSettingsCredentials();
        if (!record || !creds.url || !creds.token) return;
        const v = String(valueWidget.value ?? "").trim();
        fetchFaceUrl(record, creds).then(url => {
            if (!url) return;
            // Something else was picked while this was in flight: this face
            // belongs to a value that is no longer selected.
            if (String(valueWidget.value ?? "").trim() !== v) {
                URL.revokeObjectURL(url);
                return;
            }
            faceWidget.setUrl(url);
        }).catch(() => {});
    };

    // A hash is what the workflow stores and it is not a name anyone knows, so
    // it is drawn only until the lookup below comes back — and left in place if
    // it never does (no credentials, server down, file forgotten off the shelf).
    // That same lookup is where the node's picture comes from: a reloaded
    // workflow has a digest and nothing else to draw with.
    const labelFromValue = () => {
        const v = String(valueWidget.value ?? "").trim();
        setLabel(v ? (v.length > 12 ? `${v.slice(0, 10)}…` : `#${v}`) : "");
        if (!v) {
            showFace(null);
            remember(null);
            return;
        }
        forgetStaleModel(node, valueWidget.name, lockKind(fileKind), v);
        const creds = getSettingsCredentials();
        // No lookup, so no face: the one showing is the previous file's.
        if (!creds.url || !creds.token) {
            showFace(null);
            return;
        }
        shelfRecordFor(v, creds, fileKind).then(record => {
            // The user may have picked something else while this was in
            // flight; labelling with the old file's name would be a lie, and
            // drawing its face doubly so.
            if (String(valueWidget.value ?? "").trim() !== v) return;
            // Nor if the server changed while it was in flight: this is the
            // old one's record.
            if (getSettingsCredentials().url !== creds.url) return;
            const name = nameOf(record);
            if (name) setLabel(name);
            if (record) remember(record);
            showFace(record);
        });
    };

    const prevConfigure = node.onConfigure;
    node.onConfigure = function (data) {
        prevConfigure?.call(this, data);
        labelFromValue();
    };

    browseBtn = node.addWidget(
        "button",
        browse,
        null,
        () => {
            const creds = getSettingsCredentials();
            if (!creds.url || !creds.token) {
                alert(`PixlStash: no URL or API token is set. ${TOKEN_FIX}`);
                return;
            }
            openAdapterPicker(valueWidget, creds, { fileKind, ...filters() }, (record) => {
                setLabel(nameOf(record)
                         || String(record.sha256 ?? record.id ?? "").slice(0, 10));
                remember(record);
                showFace(record);
            }).catch(err => alert(`PixlStash picker error: ${err.message}`));
        },
        { serialize: false },
    );

    faceWidget = addShelfFaceWidget(node, `${valueWidget.name}_face`);

    labelFromValue();
}

/**
 * Hide a hash/id widget and drive it from the shelf Browse modal, via one
 * custom row holding a button and a small favicon side by side.
 *
 * VAE / CLIP / Checkpoint Loaders: unlike `addShelfBrowseButton` above, the
 * button here is a plain `<button>` we draw ourselves rather than a native
 * LiteGraph widget, because that's what it takes to put the favicon in the
 * same row instead of a row of its own — CSS truncates the label with an
 * ellipsis and shows the untruncated text as a tooltip, so this needs none of
 * the `fitLabel`/`onResize` machinery the native-button version does.
 *
 * @param {Object}   node        the LiteGraph node
 * @param {Object}   valueWidget the hidden widget the modal writes
 * @param {Object}   opts        { fileKind, browse, picked, from?, filters? }
 */
function addShelfBrowseButtonInline(node, valueWidget, opts) {
    const { fileKind, browse, picked, from, filters = () => ({}) } = opts;
    // The widget a pick writes the shelf's own id into, beside its value: a
    // row id means nothing on another PixlStash, and this says whose it is.
    // Written by a pick and by nothing else. Filled in on load, it would say
    // an id from somewhere else was picked here.
    const fromWidget = from ? node.widgets?.find(w => w.name === from) : null;
    if (fromWidget) {
        fromWidget.hidden = true;
        fromWidget.computeSize = () => [0, -4];
    }
    const remember = (record) => rememberModels(node, valueWidget.name, record
        ? [modelEntry(valueWidget.name, lockKind(fileKind), record)]
        : []);

    valueWidget.hidden = true;
    valueWidget.computeSize = () => [0, -4];

    const row = document.createElement("div");
    row.style.cssText = "display:flex; align-items:center; gap:6px; width:100%; height:100%;";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.style.cssText = `
        flex:1 1 auto; min-width:0; height:22px; padding:0 8px;
        border-radius:4px; border:1px solid #4a4a4a; background:#353535; color:#eee;
        font: 11px inherit; cursor:pointer; overflow:hidden;
        text-overflow:ellipsis; white-space:nowrap;
    `;
    btn.addEventListener("mouseenter", () => { btn.style.background = "#404040"; });
    btn.addEventListener("mouseleave", () => { btn.style.background = "#353535"; });

    const img = document.createElement("img");
    img.style.cssText = `flex:0 0 auto; width:${SHELF_ICON_SIZE}px; height:${SHELF_ICON_SIZE}px; `
        + "object-fit:cover; border-radius:3px; display:none;";

    // The file's icon or generated mark, while it has no picture of its own.
    const mark = document.createElement("span");
    mark.style.cssText = `flex:0 0 auto; width:${SHELF_ICON_SIZE}px; height:${SHELF_ICON_SIZE}px; `
        + "border-radius:3px; display:none; align-items:center; justify-content:center; "
        + "font-weight:700;";

    // A picture the browser cannot decode leaves the mark showing, but only
    // when the current `src` is the one that broke (see addShelfFaceWidget).
    img.addEventListener("error", () => {
        if (!img.getAttribute("src") || !img.complete || img.naturalWidth) return;
        img.style.display = "none";
        if (mark.childNodes.length) mark.style.display = "flex";
    });

    row.append(btn, img, mark);
    addShelfDOMWidget(node, `${valueWidget.name}_browse`, row);

    // Before anything that labels: `setLabel` records what it drew.
    const drawn = followOnDraw(node, () => String(valueWidget.value ?? "").trim(), () => labelFromValue());
    const setLabel = (text) => {
        const fullLabel = text ? `${picked}: ${text}` : browse;
        btn.textContent = fullLabel;
        btn.title = fullLabel;
        drawn();
    };

    let currentUrl = null;
    const showFace = (record) => {
        if (currentUrl) URL.revokeObjectURL(currentUrl);
        currentUrl = null;
        img.removeAttribute("src");
        img.style.display = "none";
        if (record) paintMark(mark, record, { named: true });
        mark.style.display = record ? "flex" : "none";

        const creds = getSettingsCredentials();
        if (!record || !creds.url || !creds.token) return;
        const v = String(valueWidget.value ?? "").trim();
        fetchFaceUrl(record, creds).then(url => {
            if (!url) return;
            if (String(valueWidget.value ?? "").trim() !== v) {
                URL.revokeObjectURL(url);
                return;
            }
            currentUrl = url;
            img.src = url;
            img.style.display = "";
            mark.style.display = "none";
            node.setDirtyCanvas?.(true, true);
        }).catch(() => {});
    };

    const labelFromValue = () => {
        const v = String(valueWidget.value ?? "").trim();
        setLabel(v ? (v.length > 12 ? `${v.slice(0, 10)}…` : `#${v}`) : "");
        if (!v) {
            if (fromWidget) fromWidget.value = "";
            showFace(null);
            remember(null);
            return;
        }
        forgetStaleModel(node, valueWidget.name, lockKind(fileKind), v);
        const creds = getSettingsCredentials();
        // No lookup, so no face: the one showing is the previous file's.
        if (!creds.url || !creds.token) {
            showFace(null);
            return;
        }
        shelfRecordFor(v, creds, fileKind).then(record => {
            if (String(valueWidget.value ?? "").trim() !== v) return;
            // Nor if the server changed while it was in flight: this is the
            // old one's record.
            if (getSettingsCredentials().url !== creds.url) return;
            const name = nameOf(record);
            if (name) setLabel(name);
            if (record) remember(record);
            showFace(record);
        });
    };

    const prevConfigure = node.onConfigure;
    node.onConfigure = function (data) {
        prevConfigure?.call(this, data);
        labelFromValue();
    };

    btn.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const creds = getSettingsCredentials();
        if (!creds.url || !creds.token) {
            alert(`PixlStash: no URL or API token is set. ${TOKEN_FIX}`);
            return;
        }
        openAdapterPicker(valueWidget, creds, { fileKind, ...filters() }, (record, shelfId) => {
            if (fromWidget) fromWidget.value = shelfId ?? "";
            setLabel(nameOf(record) || String(record.sha256 ?? record.id ?? "").slice(0, 10));
            remember(record);
            showFace(record);
        }).catch(err => alert(`PixlStash picker error: ${err.message}`));
    });

    const prevRemoved = node.onRemoved;
    node.onRemoved = function () {
        prevRemoved?.call(this);
        if (currentUrl) URL.revokeObjectURL(currentUrl);
    };

    labelFromValue();
}

// ---------------------------------------------------------------------------
// The Multi Adapter Loader's rows
// ---------------------------------------------------------------------------
//
// The node's state is twenty-four flat widgets (adapter_rows.js says why they
// are flat), all hidden. What is drawn instead is one DOM widget over them: a
// row per picked adapter with its picture, its person, its trigger word, both
// strengths and Remove, then the Browse button and Add row.
//
// Nothing here is state of its own except how many *empty* rows Add row has
// put on show, which is not saved: a reloaded graph shows its filled rows and
// no others.

const ROW_HEIGHT     = 56;
const ROW_GAP        = 4;
const ROWS_GAP       = 8;    // between the widget's blocks
const ROWS_MIN_WIDTH = 380;  // two strength fields beside a name that is still a name

const ROWS_INPUT_CSS = "background:var(--comfy-input-bg,#222); color:var(--input-text,#ddd); "
    + "border:1px solid var(--border-color,#4e4e4e); font:inherit; box-sizing:border-box;";
const ROWS_MUTED = "color:var(--descrip-text,#999);";

// Who is on a row, and what else of theirs could be: asked for once per
// server and kept, like the dropdowns, until the connection settings change.
const _rowLookups = new Map();

function rowLookup(key, path, extraParams) {
    const creds = getSettingsCredentials();
    const full = `${creds.url}|${key}`;
    if (!_rowLookups.has(full)) {
        _rowLookups.set(full, proxyFetch(path, creds, extraParams).catch(() => {
            _rowLookups.delete(full);   // a failure is not an answer worth keeping
            return null;
        }));
    }
    return _rowLookups.get(full);
}

/**
 * On a canvas opened from PixlStash, a `base_model` nobody picked takes the
 * family of that workflow's checkpoint, so Browse opens on what fits it.
 *
 * Answered after the node holds its saved values (a graph sets them after
 * creating the node), so a family somebody picked is never replaced.
 */
function fillBaseModelFromWorkflow(node, baseWidget) {
    const key = linkedWorkflow();
    const creds = getSettingsCredentials();
    if (!key || !creds.url || !creds.token) return;
    rowLookup(`people|${key}`, "/pixlstash/workflow_people", { workflow_key: key }).then(data => {
        const label = typeof data?.family_label === "string" ? data.family_label : "";
        if (!label || isRealComboValue(baseWidget.value)) return;
        baseWidget.value = label;
        baseWidget.callback?.(label);
        node.setDirtyCanvas?.(true, false);
    });
}

/**
 * Put `text` on the clipboard. `navigator.clipboard` exists only on a secure
 * origin, and a ComfyUI reached over plain http on a LAN is not one, so there
 * the old selection-based copy does it.
 */
async function copyText(text) {
    if (navigator.clipboard?.writeText) return navigator.clipboard.writeText(text);
    const field = el("textarea", { value: text, style: "position:fixed; opacity:0;" });
    document.body.appendChild(field);
    field.select();
    const copied = document.execCommand("copy");
    field.remove();
    if (!copied) throw new Error("copy refused");
}

async function characterName(id) {
    const list = await rowLookup("characters", "/pixlstash/characters");
    return (Array.isArray(list) ? list : []).find(c => String(c?.id) === id)?.name ?? null;
}

/**
 * What a row's adapter can be swapped for without the grid: the same person's
 * adapters for the same base model, one per stack — the choice a people card
 * carries. Always holds `record` itself, so a row whose file is one epoch of a
 * run, not its cover, is still offered as what it is.
 */
async function alternativesFor(record, personId) {
    const data = await rowLookup(`adapters|${personId}`, "/pixlstash/adapters", {
        file_kind:    "adapter",
        character_id: personId,
    });
    const base = (r) => r.base_model_canonical ?? r.base_model ?? null;
    // Stacks first, then the person, as the grid folds them: what a row
    // offers is what a people card would.
    const same = collapseStacks(offerable(data?.adapters ?? []).filter(r => r.sha256))
        .filter(r => base(r) === base(record) && personOf(r) === personId);
    return same.some(r => r.sha256 === record.sha256) ? same : [record, ...same];
}

function addAdapterRows(node, { showWidget, kindWidget, baseWidget }) {
    const widgets = new Map((node.widgets ?? []).map(w => [w.name, w]));
    for (let row = 1; row <= ROWS; row++) {
        for (const field of ["adapter_sha256", "strength_model", "strength_clip"]) {
            const w = widgets.get(rowField(field, row));
            if (!w) return;
            w.hidden = true;
            w.computeSize = () => [0, -4];
        }
    }

    // `show` is the Python combo's two values, read off the widget rather than
    // spelled again here: the second is the people view.
    const isPeople = () => showWidget.value === showWidget.options?.values?.[1];
    const gridFilters = () => ({
        fileKind:  "adapter",
        kind:      adapterKindFilter(kindWidget.value),
        baseModel: isRealComboValue(baseWidget.value) ? baseWidget.value : "",
    });

    const box = el("div", {
        style: `display:flex; flex-direction:column; gap:${ROWS_GAP}px; width:100%; `
            + "box-sizing:border-box; font:12px sans-serif; color:var(--input-text,#ddd); overflow:hidden;",
    });
    let height = 0;
    const rowsWidget = addShelfDOMWidget(node, "adapter_rows", box);
    rowsWidget.computeLayoutSize = () => ({ minHeight: height, maxHeight: height, minWidth: ROWS_MIN_WIDTH });

    // Rows an opened workflow fills after the node is made are drawn too.
    const drawn = followOnDraw(node, () => `${showWidget.value}|${JSON.stringify(readRows(widgets))}`, render);

    let shown = 0;       // rows drawn: the filled ones, plus any Add row has shown
    let generation = 0;  // bumped per redraw, so a late lookup knows its row is gone

    // digest → its picture, kept across redraws so a strength edit or a row
    // moving up does not ask for the same face again.
    const faces = new Map();
    const faceFor = (record, creds) => {
        const key = `${creds.url}|${record.sha256}`;
        if (!faces.has(key)) faces.set(key, fetchFaceUrl(record, creds).catch(() => null));
        return faces.get(key);
    };
    const dropFaces = (keep) => {
        for (const [key, pending] of faces) {
            if (keep.has(key)) continue;
            faces.delete(key);
            pending.then(url => { if (url) URL.revokeObjectURL(url); });
        }
    };

    const needCredentials = () => {
        const creds = getSettingsCredentials();
        if (creds.url && creds.token) return creds;
        alert(`PixlStash: no URL or API token is set. ${TOKEN_FIX}`);
        return null;
    };

    /** A button inside the widget; the canvas never sees its click. */
    const button = (label, css, onClick) => {
        const b = el("button", { type: "button", textContent: label, style: ROWS_INPUT_CSS + "cursor:pointer; " + css });
        b.addEventListener("click", (e) => {
            e.preventDefault();
            e.stopPropagation();
            onClick();
        });
        return b;
    };

    function strengthInput(field, rowNumber, label) {
        const w = widgets.get(rowField(field, rowNumber));
        const input = el("input", {
            type:  "number",
            step:  "0.05",
            title: `Row ${rowNumber}: how strongly it patches ${label}. Can be negative.`,
            style: ROWS_INPUT_CSS + "flex:none; width:58px; height:24px; border-radius:12px; text-align:center; padding:0 2px;",
        });
        input.value = Number(w.value).toFixed(2);
        input.addEventListener("change", () => {
            const typed = Number(input.value);
            // The Python range. An emptied field is not a strength: put back
            // what the row had.
            if (input.value !== "" && Number.isFinite(typed)) {
                w.value = Math.min(100, Math.max(-100, typed));
                w.callback?.(w.value);
                drawn();   // this row shows it already: no rebuild under the cursor
            }
            input.value = Number(w.value).toFixed(2);
            node.setDirtyCanvas?.(true, true);
        });
        return input;
    }

    function removeButton(index) {
        return button("✕", "flex:none; width:22px; height:22px; padding:0; border-color:transparent; "
            + "background:transparent; border-radius:5px; " + ROWS_MUTED, () => {
            const rows = readRows(widgets);
            // Past the filled rows it is an empty one, and only the count goes.
            if (index < rows.length) {
                rows.splice(index, 1);
                writeRows(widgets, rows);
            }
            shown = Math.max(0, shown - 1);
            render();
        });
    }

    const rowShell = (index, css) => {
        const line = el("div", {
            style: `flex:none; height:${ROW_HEIGHT}px; display:flex; align-items:center; gap:8px; `
                + "padding:0 6px 0 8px; border-radius:7px; box-sizing:border-box; " + css,
        });
        line.appendChild(el("span", {
            textContent: String(index + 1),
            style:       "flex:none; width:12px; text-align:center; font-size:11px; " + ROWS_MUTED,
        }));
        return line;
    };

    function filledRow(row, index, mine) {
        const input = rowField("adapter_sha256", index + 1);
        const digest = row.adapter_sha256;
        const line = rowShell(index, "background:var(--comfy-input-bg,#292b30);");

        // Until the shelf answers, and for good if it never does, the row is
        // the name saved with the workflow, or failing that the digest.
        const saved = recordedModels(node).find(e => e?.input === input && e.sha256 === digest);
        const face = el("div", {
            textContent: "…",
            style: "flex:none; width:44px; height:44px; border-radius:6px; overflow:hidden; display:flex; "
                + "align-items:center; justify-content:center; font-weight:700; font-size:15px; "
                + "background:var(--comfy-menu-bg,#25272b); " + ROWS_MUTED,
        });
        const nameCss = "font-weight:600; font-size:13px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;";
        const name = el("div", {
            textContent: saved?.display_name || saved?.filename || `${digest.slice(0, 10)}…`,
            style:       nameCss,
        });
        const person = el("span", { style: "overflow:hidden; text-overflow:ellipsis;" });
        const trigger = el("span", {
            title: "Click to copy. The prompt has to say it; this node does not touch the prompt.",
            style: "flex:none; max-width:60%; overflow:hidden; text-overflow:ellipsis; cursor:copy; display:none; "
                + "font:11px/1.5 monospace; background:var(--comfy-menu-bg,#1a1c1f); color:#cfe38a; "
                + "border-radius:4px; padding:0 6px;",
        });
        const sub = el("div", {
            style: "display:flex; gap:8px; align-items:center; font-size:11px; white-space:nowrap; overflow:hidden; " + ROWS_MUTED,
        });
        sub.append(person, trigger);
        const body = el("div", { style: "flex:1; min-width:0; display:flex; flex-direction:column; gap:4px;" });
        body.append(name, sub);
        line.append(
            face, body,
            strengthInput("strength_model", index + 1, "the model"),
            strengthInput("strength_clip", index + 1, "CLIP"),
            removeButton(index),
        );

        const creds = getSettingsCredentials();
        if (!creds.url || !creds.token) return line;

        shelfRecordFor(digest, creds, "adapter").then(record => {
            if (!record || mine !== generation) return;
            if (getSettingsCredentials().url !== creds.url) return;
            rememberModels(node, input, [modelEntry(input, "adapter", record)]);

            name.textContent = nameOf(record) || name.textContent;
            name.title       = record.filename || "";
            // The face clips its picture's corners, so the tab sits inside.
            paintMark(face, record, { inside: true });
            faceFor(record, creds).then(url => {
                if (!url || mine !== generation) return;
                const picture = el("img", { src: url, style: "width:100%; height:100%; object-fit:cover; display:block;" });
                // One the browser cannot decode puts the mark back.
                picture.addEventListener("error", () => paintMark(face, record, { inside: true }));
                face.style.background = "";
                face.replaceChildren(picture);
            });

            const words = triggerText(record);
            if (words) {
                trigger.textContent   = words;
                trigger.style.display = "";
                trigger.addEventListener("click", (e) => {
                    e.stopPropagation();
                    copyText(words).then(() => {
                        trigger.textContent = "copied";
                        setTimeout(() => { trigger.textContent = words; }, 900);
                    }).catch(() => {});
                });
            }

            const personId = personOf(record);
            person.textContent = personId ? `Character #${personId}` : "no person";
            if (!personId) return;
            characterName(personId).then(known => {
                if (known && mine === generation) person.textContent = known;
            });
            // The choice a people card carries, kept on the row: swapping one
            // of this person's adapters for another does not need the grid.
            alternativesFor(record, personId).then(options => {
                if (mine !== generation || options.length < 2) return;
                const select = el("select", {
                    title: `${options.length} of this person's adapters fit`,
                    style: ROWS_INPUT_CSS + nameCss + "max-width:100%; border-radius:4px; padding:1px 2px;",
                });
                for (const option of options) {
                    select.appendChild(el("option", {
                        value:       option.sha256,
                        textContent: nameOf(option) || option.sha256.slice(0, 12),
                    }));
                }
                select.value = record.sha256;
                select.addEventListener("change", () => {
                    // The digest alone: the row keeps its place and strengths.
                    const w = widgets.get(input);
                    w.value = select.value;
                    w.callback?.(w.value);
                    render();
                });
                name.replaceWith(select);
            });
        });
        return line;
    }

    function emptyRow(index) {
        const line = rowShell(index, "border:1px solid var(--border-color,#4a4d56); " + ROWS_MUTED);
        line.append(
            el("span", { textContent: "Empty. Loads nothing.", style: "flex:1;" }),
            button("Pick…", "flex:none; height:22px; padding:0 9px; border-radius:4px;", () => {
                const creds = needCredentials();
                if (!creds) return;
                // The rows are packed, so the first empty widget is the one
                // after the last filled row, whichever empty row was clicked.
                const target = widgets.get(rowField("adapter_sha256", readRows(widgets).length + 1));
                openAdapterPicker(target, creds, gridFilters(), render)
                    .catch(err => alert(`PixlStash picker error: ${err.message}`));
            }),
            removeButton(index),
        );
        return line;
    }

    function browse() {
        const creds = needCredentials();
        if (!creds) return;
        openAdapterPicker(null, creds, {
            ...gridFilters(),
            several: {
                picked: readRows(widgets).map(r => r.adapter_sha256),
                limit:  ROWS,
                people: isPeople(),
                // Opened from PixlStash: the people are that workflow's.
                workflowKey: linkedWorkflow(),
                // The switch in the grid is this node's `show` setting. It
                // arrives on confirm only, with the rows.
                onView: (people) => {
                    showWidget.value = showWidget.options?.values?.[people ? 1 : 0] ?? showWidget.value;
                    showWidget.callback?.(showWidget.value);
                },
            },
        }, (digests, replaced) => {
            writeRows(widgets, withPicks(readRows(widgets), digests, replaced));
            shown = 0;   // an empty row left on show is not one of the picks
            render();
        }).catch(err => alert(`PixlStash picker error: ${err.message}`));
    }

    function render() {
        const mine = ++generation;
        const rows = readRows(widgets);
        // Packs the rows: a gap that something other than this widget wrote
        // closes here, so the canvas never draws one.
        writeRows(widgets, rows);
        drawn();
        shown = Math.min(ROWS, Math.max(shown, rows.length));
        const people = isPeople();
        const creds = getSettingsCredentials();
        dropFaces(new Set(rows.map(r => `${creds.url}|${r.adapter_sha256}`)));
        // A saved name follows its adapter to whichever row that is on now:
        // for one the shelf no longer has, it is all there is to show.
        const saved = recordedModels(node);
        for (let row = 1; row <= ROWS; row++) {
            const input = rowField("adapter_sha256", row);
            const digest = rows[row - 1]?.adapter_sha256;
            const entry = digest && saved.find(e => e?.sha256 === digest);
            rememberModels(node, input, entry ? [{ ...entry, input }] : []);
        }

        const blocks = [];   // [element, height]
        if (rows.length) {
            const head = el("div", {
                style: "flex:none; height:12px; display:flex; justify-content:flex-end; gap:8px; padding-right:36px; "
                    + "font-size:10px; line-height:12px; letter-spacing:.07em; text-transform:uppercase; " + ROWS_MUTED,
            });
            for (const label of ["model", "clip"]) {
                head.appendChild(el("span", { textContent: label, style: "width:58px; text-align:center;" }));
            }
            blocks.push([head, 12]);
        } else if (!shown) {
            blocks.push([el("div", {
                textContent: `No ${people ? "person" : "adapter"} added. The workflow runs without adapters.`,
                style:       "flex:none; height:30px; line-height:15px; overflow:hidden; " + ROWS_MUTED,
            }), 30]);
        }
        if (shown) {
            const list = el("div", { style: `flex:none; display:flex; flex-direction:column; gap:${ROW_GAP}px;` });
            for (let index = 0; index < shown; index++) {
                list.appendChild(index < rows.length ? filledRow(rows[index], index, mine) : emptyRow(index));
            }
            blocks.push([list, shown * ROW_HEIGHT + (shown - 1) * ROW_GAP]);
        }
        // The button says what the grid holds.
        blocks.push([button(people ? "Browse people…" : "Browse adapters…",
            "flex:none; height:26px; border-radius:13px;", browse), 26]);

        const foot = el("div", {
            style: "flex:none; height:18px; display:flex; align-items:center; justify-content:space-between; font-size:11px; " + ROWS_MUTED,
        });
        const add = button("+ Add row", "border-color:transparent; background:transparent; padding:0; font-size:12px;", () => {
            shown = Math.min(ROWS, shown + 1);
            render();
        });
        add.disabled = shown >= ROWS;
        if (add.disabled) add.style.cssText += "opacity:.4; cursor:default;";
        foot.append(add, el("span", { textContent: `${shown} of ${ROWS} rows` }));
        blocks.push([foot, 18]);

        box.replaceChildren(...blocks.map(([element]) => element));
        // ComfyUI insets a DOM widget's element by the widget's margin on every
        // side, so the height asked for is the content's plus that, twice.
        height = blocks.reduce((sum, [, h]) => sum + h, 0) + ROWS_GAP * (blocks.length - 1)
            + 2 * (rowsWidget.margin ?? 10);

        // The node is as tall as its rows: grown when one is added, and taken
        // back in when one goes. Its width is the owner's to keep.
        const size = node.computeSize();
        node.setSize([Math.max(node.size?.[0] ?? 0, size[0]), size[1]]);
        node.setDirtyCanvas?.(true, true);
    }

    const prevShow = showWidget.callback;
    showWidget.callback = (...args) => {
        prevShow?.(...args);
        render();
    };

    const prevConfigure = node.onConfigure;
    node.onConfigure = function (data) {
        prevConfigure?.call(this, data);
        shown = 0;
        render();
    };

    const prevRemoved = node.onRemoved;
    node.onRemoved = function () {
        prevRemoved?.call(this);
        generation++;
        dropFaces(new Set());
    };

    render();
}

app.registerExtension({
    name: "ComfyUI.PixlStash",

    // ------------------------------------------------------------------
    // 1. Register ComfyUI settings
    // ------------------------------------------------------------------
    async setup() {
        // Every one of these invalidates the cached dropdowns and version:
        // they all change which server answers, or whether it answers at all.
        app.ui.settings.addSetting({
            id:           S_URL,
            name:         "PixlStash: Server URL",
            type:         "text",
            defaultValue: "http://localhost:8000",
            tooltip:      "Base URL of your PixlStash instance.",
            onChange:     _invalidateAll,
        });
        app.ui.settings.addSetting({
            id:           S_TOKEN,
            name:         "PixlStash: API Token",
            type:         "text",
            defaultValue: "",
            tooltip:      "Bearer token — stored here, never in workflow JSON.",
            onChange:     _invalidateAll,
        });
        app.ui.settings.addSetting({
            id:           S_SSL,
            name:         "PixlStash: Verify SSL",
            type:         "boolean",
            defaultValue: true,
            tooltip:      "Disable to accept self-signed certificates.",
            onChange:     _invalidateAll,
        });
        // Credentials (URL / token / Verify SSL) live only in these ComfyUI
        // settings.  ComfyUI persists them server-side, so the PixlStash nodes
        // read them directly at execution time (see connection.read_credentials).
        // Nothing is injected into the prompt or saved into workflow JSON.
    },

    // ------------------------------------------------------------------
    // 2. Per-node customisation
    // ------------------------------------------------------------------
    async beforeRegisterNodeDef(nodeType, nodeData) {

        // ============================================================
        // Version banner — overlay all PixlStash nodes when server is
        // older than the minimum required version for that node type.
        // ============================================================
        if (nodeData.name in NODE_MIN_VERSION) {
            const _nodeTypeName = nodeData.name;
            const _origFG = nodeType.prototype.onDrawForeground;
            nodeType.prototype.onDrawForeground = function (ctx) {
                _origFG?.call(this, ctx);
                if (!_drawVersionBanner(ctx, this, _nodeTypeName)) {
                    _drawServerInfo(ctx, this, _nodeTypeName);
                }
            };
        }

        // ============================================================
        // Project Loader — dynamic project list + cascade reset
        // ============================================================
        if (nodeData.name === "PixlStashProjectLoader") {
            const orig = nodeType.prototype.onNodeCreated;
            nodeType.prototype.onNodeCreated = function () {
                orig?.call(this);
                const w = this.widgets?.find(x => x.name === "pixlstash_project");
                if (!w) return;
                bindDynamicValues(this, w, "projects", () => null);
                const prevCb = w.callback;
                w.callback = (...args) => {
                    prevCb?.(...args);
                    resetDownstreamFilters(this);
                };
            };
        }

        if (STUDIO_LISTS[nodeData.name]) {
            const orig = nodeType.prototype.onNodeCreated;
            nodeType.prototype.onNodeCreated = function () {
                orig?.call(this);
                bindStudio(this, STUDIO_LISTS[nodeData.name]);
            };
        }

        // ============================================================
        // Set Loader — dynamic set list, filtered by upstream project
        // ============================================================
        if (nodeData.name === "PixlStashSetLoader") {
            const orig = nodeType.prototype.onNodeCreated;
            nodeType.prototype.onNodeCreated = function () {
                orig?.call(this);
                const w = this.widgets?.find(x => x.name === "pixlstash_set");
                if (!w) return;
                bindDynamicValues(this, w, "sets",
                    () => findUpstreamProjectId(this) || null);
            };
        }

        // ============================================================
        // Character Loader — dynamic character list, filtered by upstream project
        // ============================================================
        if (nodeData.name === "PixlStashCharacterLoader") {
            const orig = nodeType.prototype.onNodeCreated;
            nodeType.prototype.onNodeCreated = function () {
                orig?.call(this);
                const w = this.widgets?.find(x => x.name === "pixlstash_character");
                if (!w) return;
                bindDynamicValues(this, w, "characters",
                    () => findUpstreamProjectId(this) || null);
            };
        }

        // ============================================================
        // Workflow Set Loader — dynamic list of the shelf's hand-made sets
        // ============================================================
        if (nodeData.name === "PixlStashWorkflowSetLoader") {
            const orig = nodeType.prototype.onNodeCreated;
            nodeType.prototype.onNodeCreated = function () {
                orig?.call(this);
                const w = this.widgets?.find(x => x.name === "pixlstash_workflow_set");
                if (!w) return;
                bindDynamicValues(this, w, "workflow_sets", () => null);

                const prevCb = w.callback;
                w.callback = (...args) => {
                    prevCb?.(...args);
                    // The old set's files are not this one's, even if the
                    // new set cannot be read.
                    rememberModels(this, w.name, []);
                    rememberWorkflowSetModels(this, w);
                };
                const prevConfigure = this.onConfigure;
                this.onConfigure = function (data) {
                    prevConfigure?.call(this, data);
                    rememberWorkflowSetModels(this, w);
                };
            };
        }

        // ============================================================
        // PixlStash Picture Loader  — Browse button + hide credential widgets
        // ============================================================
        if (nodeData.name === "PixlStashPictureLoader") {
            const orig = nodeType.prototype.onNodeCreated;
            nodeType.prototype.onNodeCreated = function () {
                orig?.call(this);

                const picIdsWidget = this.widgets?.find(w => w.name === "picture_ids");
                if (!picIdsWidget) return;

                // Re-load inline previews when a saved workflow is restored,
                // and when an opened one fills the ids in after the node is
                // made. The picker loads its own pick's (`_pixlstashIds`).
                const idsOf = () => (picIdsWidget.value ?? "")
                    .split(",")
                    .map(s => Number(s.trim()))
                    .filter(n => n > 0);
                const showPreviews = () => {
                    drawn();
                    const ids = idsOf();
                    // Shown already, unless ComfyUI has since dropped them.
                    if (this._pixlstashIds === ids.join(",")
                        && (ids.length ? this.imgs?.length : true)) return;
                    const creds = getSettingsCredentials();
                    if (creds.url && creds.token) {
                        updateNodePreviews(this, ids, creds).catch(() => {});
                    }
                };
                const drawn = followOnDraw(this, () => idsOf().join(","), showPreviews);
                drawn();   // a new node has nothing to show yet
                const prevConfigure = this.onConfigure;
                this.onConfigure = function (data) {
                    prevConfigure?.call(this, data);
                    showPreviews();
                };

                // Hide the raw text widget \u2014 values are managed by the Browse button.
                picIdsWidget.hidden = true;
                picIdsWidget.computeSize = () => [0, -4];
                // And the library they are from, which the picker writes too.
                const libraryWidget = this.widgets?.find(w => w.name === "library");
                if (libraryWidget) {
                    libraryWidget.hidden = true;
                    libraryWidget.computeSize = () => [0, -4];
                }

                this.addWidget(
                    "button",
                    "Browse PixlStash\u2026",
                    null,
                    () => {
                        const creds = getSettingsCredentials();
                        if (!creds.url || !creds.token) {
                            alert(`PixlStash: no URL or API token is set. ${TOKEN_FIX}`);
                            return;
                        }
                        const filters = {
                            projectId:   getWiredValue(this, "pixlstash_project"),
                            setId:       getWiredValue(this, "pixlstash_set"),
                            characterId: getWiredValue(this, "pixlstash_character"),
                        };
                        openPicker(this, picIdsWidget, creds, filters)
                            .catch(err => alert(`PixlStash picker error: ${err.message}`));
                    },
                    { serialize: false },
                );
            };
        }

        // ============================================================
        // PixlStash Adapter Loader — dynamic base-model list + Browse grid
        // ============================================================
        if (nodeData.name === "PixlStashAdapterLoader") {
            const orig = nodeType.prototype.onNodeCreated;
            nodeType.prototype.onNodeCreated = function () {
                orig?.call(this);

                const shaWidget   = this.widgets?.find(w => w.name === "adapter_sha256");
                const kindWidget  = this.widgets?.find(w => w.name === "adapter_kind");
                const baseWidget  = this.widgets?.find(w => w.name === "base_model");
                if (!shaWidget || !kindWidget || !baseWidget) return;

                bindDynamicValues(this, baseWidget, "base_models", () => null);
                fillBaseModelFromWorkflow(this, baseWidget);

                // adapter_kind / base_model are deliberately NOT chained to
                // clear adapter_sha256. They only narrow the Browse grid — the
                // node ignores them — so a selection that no longer matches
                // them still resolves correctly, and wiping it because someone
                // flipped a dropdown to see what was there would destroy real
                // state with no undo.
                addShelfBrowseButton(this, shaWidget, {
                    fileKind: "adapter",
                    browse:   "Browse adapters…",
                    picked:   "Adapter",
                    filters:  () => ({
                        kind:        adapterKindFilter(kindWidget.value),
                        baseModel:   isRealComboValue(baseWidget.value) ? baseWidget.value : "",
                        // Character wins over set: GET /adapters 400s if given
                        // both. Mirrored in nodes/adapter_loader.py.
                        characterId: getWiredValue(this, "pixlstash_character"),
                        setId:       getWiredValue(this, "pixlstash_set"),
                        workflowSetId: getWiredValue(this, "pixlstash_workflow_set"),
                    }),
                });
            };
        }

        // ============================================================
        // PixlStash Multi Adapter Loader — the same grid, several rows
        // ============================================================
        if (nodeData.name === "PixlStashMultiAdapterLoader") {
            const orig = nodeType.prototype.onNodeCreated;
            nodeType.prototype.onNodeCreated = function () {
                orig?.call(this);

                const showWidget = this.widgets?.find(w => w.name === "show");
                const kindWidget = this.widgets?.find(w => w.name === "adapter_kind");
                const baseWidget = this.widgets?.find(w => w.name === "base_model");
                if (!showWidget || !kindWidget || !baseWidget) return;

                bindDynamicValues(this, baseWidget, "base_models", () => null);
                fillBaseModelFromWorkflow(this, baseWidget);
                addAdapterRows(this, { showWidget, kindWidget, baseWidget });
            };
        }

        // ============================================================
        // The other shelf loaders — a Browse grid and nothing else
        // ============================================================
        // No kind or base-model widget on these: /checkpoints takes neither,
        // and for a VAE or a text encoder the modal's search box is the whole
        // of the narrowing anyone needs. The CLIP loader gets two buttons
        // because it takes two files — one for SD/SDXL, two for Flux and SD3.
        const SHELF_BROWSERS = {
            "PixlStashVAELoader": [
                { widget: "vae_sha256", fileKind: "vae", browse: "Browse VAEs…", picked: "VAE" },
            ],
            "PixlStashCLIPLoader": [
                { widget: "clip_sha256",   fileKind: "text_encoder", browse: "Browse text encoders…",      picked: "Encoder" },
                { widget: "clip_sha256_2", fileKind: "text_encoder", browse: "Second encoder (optional)…", picked: "Encoder 2" },
            ],
            "PixlStashControlNetLoader": [
                { widget: "control_net_sha256", fileKind: "controlnet", browse: "Browse ControlNets…", picked: "ControlNet" },
            ],
            "PixlStashUpscaleModelLoader": [
                { widget: "upscale_model_sha256", fileKind: "upscaler", browse: "Browse upscalers…", picked: "Upscaler" },
            ],
            "PixlStashCheckpointLoader": [
                { widget: "checkpoint_id", fileKind: "checkpoint", browse: "Browse checkpoints…", picked: "Checkpoint", from: "shelf" },
            ],
        };
        const browsers = SHELF_BROWSERS[nodeData.name];
        if (browsers) {
            const orig = nodeType.prototype.onNodeCreated;
            nodeType.prototype.onNodeCreated = function () {
                orig?.call(this);
                for (const spec of browsers) {
                    const w = this.widgets?.find(x => x.name === spec.widget);
                    if (w) addShelfBrowseButtonInline(this, w, spec);
                }
            };
        }

    },
});
