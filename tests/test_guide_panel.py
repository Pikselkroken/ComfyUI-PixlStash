"""The PixlStash guide beside the graph (``web/js/guide_panel.js``) and its proxy.

What is pinned: the steps shown are the ones PixlStash answered, with *Save it*
ticked only once PixlStash has the canvas as it stands; the node of the next
step is the one marked, through a subgraph too; the panel follows the canvas
showing; a canvas not opened with *Clone & edit* asks nothing; what PixlStash
says is never read as HTML; and the link to the guide is built only from the
PixlStash address in the settings, and only when PixlStash says it has one.

The script runs in Node against a stand-in for ComfyUI and the page, so that
part is skipped where there is no ``node``.
"""

import asyncio
import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import _bootstrap as boot

proxy = boot.load_proxy()
ROOT = pathlib.Path(__file__).resolve().parents[1]

DRIVER = r"""
// As much of a page as the panel builds.
class El {
    constructor(tag) { Object.assign(this, { tag, children: [], attrs: {}, style: {} }); }
    append(...nodes) { for (const n of nodes) { this.children.push(n); if (n instanceof El) n.parent = this; } }
    replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
    setAttribute(name, value) { this.attrs[name] = value; }
    remove() { if (this.parent) this.parent.children = this.parent.children.filter((c) => c !== this); this.parent = null; }
    get text() { return (this.textContent ?? "") + this.children.map((c) => (c instanceof El ? c.text : c)).join(""); }
    all(test) { return [...(test(this) ? [this] : []), ...this.children.flatMap((c) => (c instanceof El ? c.all(test) : []))]; }
}
const canvasPanel = new El("div");
globalThis.document = {
    createElement: (tag) => new El(tag),
    querySelector: (q) => (q === ".graph-canvas-panel" ? canvasPanel : null),
    body: new El("body"),
};
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };

const { app } = await import("../../scripts/app.js");
const { api } = await import("../../scripts/api.js");
const link = await import("./workflow_link.js");
const { check, guideUrl, shownNode } = await import("./guide_panel.js");
const results = {};
const turns = (ms = 20) => new Promise((resolve) => setTimeout(resolve, ms));

const inner = { getNodeById: (id) => (Number(id) === 3 ? mask : null) };
const mask = { id: 3, graph: inner, boundingRect: [10, 100, 200, 80] };
const holder = { id: 12, subgraph: inner, boundingRect: [500, 100, 200, 80] };
const root = { extra: {}, getNodeById: (id) => (Number(id) === 12 ? holder : null) };
holder.graph = root;

const settings = { "PixlStash.APIToken": "example-token", "PixlStash.ServerURL": "http://127.0.0.1:9537/" };
const active = { path: "workflows/pixlstash/Mine.json", filename: "Mine", isModified: false };
let tab = null;
const tabs = {
    activeSidebarTabId: null, registered: 0,
    toggleSidebarTab(id) {
        this.activeSidebarTabId = this.activeSidebarTabId === id ? null : id;
        // As Vue does: the tab is drawn after this turn, not in it.
        if (this.activeSidebarTabId) setTimeout(() => tab.render(this.host = new El("div"))); else tab.destroy();
    },
};
const centred = [];
Object.assign(app, {
    rootGraph: root,
    canvas: { graph: root, setDirty() {}, centerOnNode: (node) => centred.push(node.id) },
    ui: { settings: { getSettingValue: (key, fallback) => settings[key] ?? fallback } },
    graphToPrompt: async () => ({ output: { 1: { class_type: "LoadImage" } } }),
    extensionManager: {
        workflow: { activeWorkflow: active }, sidebarTab: tabs,
        registerSidebarTab(made) { tab = made; tabs.registered++; },
    },
});
const step = (id, done, more = {}) => ({ id, title: `T-${id}`, text: `<b>${id}</b>`, done, node_id: null, hint: "", wire_from: "", wire_to: "", ...more });
const STEPS = {
    label: "Inpaint", title: "Make an Inpaint workflow", guide_path: "/guide/build-workflows?view=docs&task=inpaint",
    steps: [step("picture", true), step("mask-wire", false, { node_id: "12:3", hint: "wire the mask here", wire_from: "Load Image MASK", wire_to: "mask" }), step("save", false)],
};
let answer = STEPS, status = 200, sent = [];
globalThis.fetch = async (url, options) => {
    sent.push([url, JSON.parse(options.body)]);
    return { ok: status < 400, status, json: async () => answer };
};
const extension = app.extensions.at(-1);
await extension.setup();
const drawn = () => {
    const words = [], rects = [];
    const ctx = new Proxy({}, { get: (_t, name) => ({ fillText: (t) => words.push(t), roundRect: (...r) => rects.push(r), measureText: () => ({ width: 50 }) })[name] ?? (() => {}), set: () => true });
    app.canvas.onDrawForeground?.(ctx);
    return { words, rects };
};
const status_ = () => tabs.host.all((n) => n.tag === "p")[0]?.text;

{   // A canvas with no guide: no button in the sidebar, and nothing asked.
    extension.afterConfigureGraph();
    api.dispatch("graphChanged");
    await turns(450);
    results.unguided = { registered: tabs.registered, sent: sent.length };
}
{   // Clone & edit.
    root.extra[link.GUIDE_TAG] = "inpaint";
    link.linkEvents.dispatchEvent(new CustomEvent("guide", { detail: "It samples in 2 <i>passes</i>." }));
    await turns();
    const message = canvasPanel.children[0];
    results.opened = {
        registered: tabs.registered, sent: sent[0], status: status_(),
        current: tabs.host.all((n) => n.attrs["aria-current"])[0].all((n) => n.tag === "b")[0].text,
        message: message.text, html: message.all((n) => n.innerHTML !== undefined).length,
        links: [...message.all((n) => n.tag === "a"), ...tabs.host.all((n) => n.tag === "a")].map((a) => [a.href, a.rel]),
        mark: drawn(),
    };
    tabs.host.all((n) => n.tag === "button" && n.text === "Show the node")[0].onclick();
    results.opened.centred = [...centred];
    message.all((n) => n.tag === "button")[0].onclick();
    results.opened.closed = canvasPanel.children.length;
}
{   // Everything wired: saving is ComfyUI's to know, and an edit undoes it.
    answer = { ...STEPS, steps: STEPS.steps.map((s) => ({ ...s, done: s.id !== "save" })) };
    api.dispatch("graphChanged");
    await turns(450);
    const wired = status_();
    link.openings.set(active.path, { saved: true });
    link.linkEvents.dispatchEvent(new Event("saved"));
    const saved = status_();
    active.isModified = true;
    api.dispatch("graphChanged");
    await turns(450);
    results.saving = { wired, saved, edited: status_(), mark: drawn() };
    active.isModified = false;
}
{   // Two checks at once: the answer to the later one stands, however late.
    const real = globalThis.fetch;
    const slow = { ...STEPS, title: "Old" };
    globalThis.fetch = async () => { await turns(30); return { ok: true, status: 200, json: async () => slow }; };
    const first = check();
    await turns(5);
    globalThis.fetch = real;
    await check();
    await first;
    results.late = tabs.host.all((n) => n.tag === "h2")[0].text;
}
{   // What PixlStash will not answer is said, not shown as no steps left.
    answer = { detail: "PixlStash cannot read that graph." }; status = 422;
    await check();
    const refused = status_();
    answer = {}; status = 404;
    await check();
    results.refused = { refused, old: status_(), mark: drawn() };
    status = 200; answer = STEPS;
}
{   // Another tab, of a workflow that has no guide.
    delete root.extra[link.GUIDE_TAG];
    const before = sent.length;
    extension.afterConfigureGraph();
    await turns();
    results.other = { status: status_(), sent: sent.length - before, links: tabs.host.all((n) => n.tag === "a").length };
    root.extra[link.GUIDE_TAG] = "inpaint";
}
{   // The desktop app's own port: PixlStash gives no address, so there is no link.
    answer = { ...STEPS, guide_path: null };
    await check();
    results.unlinked = tabs.host.all((n) => n.tag === "a").length;
}
results.urls = [
    guideUrl("/guide/x", "https://example.com/stash/"), guideUrl("/guide/x", "javascript:alert(1)"),
    guideUrl("//example.com/x", "http://127.0.0.1:9537"), guideUrl(null, "http://127.0.0.1:9537"), guideUrl("/guide/x", ""),
];
results.nodes = [shownNode("12:3", inner, root)?.id, shownNode("12:3", root, root)?.id, shownNode("99", root, root), shownNode(null, root, root)];
console.log(JSON.stringify(results));
"""


@unittest.skipUnless(shutil.which("node"), "needs node")
class GuidePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            js = pathlib.Path(tmp, "web", "js")
            js.mkdir(parents=True)
            pathlib.Path(tmp, "package.json").write_text('{"type": "module"}')
            scripts = pathlib.Path(tmp, "scripts")
            scripts.mkdir()
            (scripts / "app.js").write_text(
                "export const app = { extensions: [],\n"
                "    registerExtension(extension) { this.extensions.push(extension); } };\n"
            )
            (scripts / "api.js").write_text(
                "const heard = {};\n"
                "export const api = {\n"
                "    addEventListener: (name, fn) => (heard[name] ??= []).push(fn),\n"
                "    dispatch: (name) => (heard[name] ?? []).forEach((fn) => fn()) };\n"
            )
            for name in ("guide_panel.js", "modal_dom.js", "workflow_link.js"):
                shutil.copy(ROOT / "web" / "js" / name, js)
            (js / "driver.js").write_text(DRIVER)
            done = subprocess.run(
                ["node", str(js / "driver.js")],
                capture_output=True,
                text=True,
                timeout=60,
            )
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.results = json.loads(done.stdout.strip().splitlines()[-1])

    def test_a_canvas_without_a_guide_asks_nothing(self):
        self.assertEqual(self.results["unguided"], {"registered": 0, "sent": 0})

    def test_clone_and_edit_opens_the_steps_and_says_why(self):
        got = self.results["opened"]
        self.assertEqual(got["registered"], 1)
        self.assertEqual(
            got["sent"],
            [
                "/pixlstash/operation_steps",
                {"operation": "inpaint", "output": {"1": {"class_type": "LoadImage"}}},
            ],
        )
        self.assertEqual(got["status"], "Mine · 1 of 3 done")
        self.assertEqual(got["current"], "T-mask-wire")
        self.assertIn("You are editing your own copy", got["message"])
        # The reason is text: markup in it is shown, never made.
        self.assertIn("convert it. It samples in 2 <i>passes</i>.", got["message"])
        self.assertEqual(got["html"], 0)
        self.assertIn("panel on the left", got["message"])
        self.assertIn("Open the Inpaint guide", got["message"])
        url = "http://127.0.0.1:9537/guide/build-workflows?view=docs&task=inpaint"
        self.assertEqual(got["links"], [[url, "noopener noreferrer"]] * 2)
        self.assertEqual(got["closed"], 0)

    def test_the_mark_is_on_the_subgraph_the_node_is_in(self):
        mark = self.results["opened"]["mark"]
        self.assertEqual(mark["words"], ["Step 2: wire the mask here"])
        self.assertEqual(mark["rects"][0][:4], [495, 95, 210, 90])
        self.assertEqual(self.results["opened"]["centred"], [12])
        self.assertEqual(self.results["nodes"], [3, 12, None, None])

    def test_saved_is_ticked_only_while_pixlstash_has_the_canvas(self):
        got = self.results["saving"]
        self.assertEqual(got["wired"], "Mine · 2 of 3 done")
        self.assertEqual(got["saved"], "Mine · 3 of 3 done")
        self.assertEqual(got["edited"], "Mine · 2 of 3 done")
        # Save has no node, so nothing is marked.
        self.assertEqual(got["mark"]["words"], [])

    def test_a_late_answer_does_not_replace_a_newer_one(self):
        self.assertEqual(self.results["late"], "Make an Inpaint workflow")

    def test_a_refusal_is_said_where_the_steps_were(self):
        got = self.results["refused"]
        self.assertIn("PixlStash cannot read that graph.", got["refused"])
        self.assertIn("restart ComfyUI", got["old"])
        self.assertEqual(got["mark"]["words"], [])

    def test_the_panel_follows_the_canvas(self):
        got = self.results["other"]
        self.assertIn("not opened with Clone & edit", got["status"])
        self.assertEqual((got["sent"], got["links"]), (0, 0))

    def test_the_link_is_built_from_the_settings_address_alone(self):
        self.assertEqual(self.results["unlinked"], 0)
        self.assertEqual(
            self.results["urls"],
            ["https://example.com/stash/guide/x", None, None, None, None],
        )


class _Request:
    def __init__(self, body):
        self._body = body
        self.headers = {"Authorization": "Bearer example-token"}
        self.rel_url = mock.Mock(query={})

    async def json(self):
        if self._body is None:
            raise ValueError("not JSON")
        return self._body


class ProxyTests(unittest.TestCase):
    def ask(self, body):
        client = mock.Mock()
        client.post.return_value = mock.Mock(json=lambda: {"steps": []})
        with mock.patch.object(proxy, "_build_client", return_value=client):
            resp = asyncio.run(proxy.proxy_operation_steps(_Request(body)))
        return resp, client.post

    def test_the_canvas_goes_to_the_operations_steps(self):
        _resp, post = self.ask({"operation": "outpaint", "output": {"1": {}}, "x": 1})
        post.assert_called_once_with(
            "/api/v1/workflow-operations/outpaint/steps",
            is_write=True,
            json={"graph": {"1": {}}},
        )

    def test_nothing_else_leaves_comfyui(self):
        """The operation goes into the path, so only a known one is sent."""
        for body in (
            None,
            [],
            {"operation": "inpaint"},
            {"operation": "inpaint", "output": []},
            {"operation": "../../users/me", "output": {}},
            {"operation": ["inpaint"], "output": {}},
            {"output": {}},
        ):
            resp, post = self.ask(body)
            post.assert_not_called()
            self.assertEqual(resp.kwargs.get("status"), 400, body)


if __name__ == "__main__":
    unittest.main()
