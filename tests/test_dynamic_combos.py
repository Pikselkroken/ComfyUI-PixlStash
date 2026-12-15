"""What a dropdown filled from PixlStash shows once its list has arrived.

The Project, Set, Character and Workflow Set pickers and both adapter loaders'
``base_model`` are declared with "(loading…)" as their only value, and
``web/js/combo_widgets.js`` fills them from the server through one getter.
Driven here through the Project Loader, which is that getter and nothing else.
Run in Node against a stand-in for ComfyUI's ``app``, so skipped where there
is none.
"""

import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

DRIVER = r"""
import { app } from "../../scripts/app.js";
import "./combo_widgets.js";

const [extension] = app.extensions;
const turns = () => new Promise((resolve) => setTimeout(resolve, 20));
let failing = false;
globalThis.fetch = async () => failing
    ? { ok: false, status: 500, json: async () => ({ error: "boom" }) }
    : { ok: true, json: async () => [{ id: 1, name: "Alpha" }] };

await extension.setup();
const nodeType = { prototype: {} };
await extension.beforeRegisterNodeDef(nodeType, { name: "PixlStashProjectLoader" });

function makeNode(value) {
    const node = Object.create(nodeType.prototype);
    node.widgets = [{ name: "pixlstash_project", value, options: { values: [value] } }];
    node.setDirtyCanvas = () => {};
    node.onNodeCreated();
    const widget = node.widgets[0];
    // ComfyUI reads the list on every draw of the node.
    const read = () => { widget.options.values; return widget.value; };
    read.list = () => widget.options.values;
    return read;
}

const results = {};
const fresh = makeNode("(loading…)");
results.while_loading = fresh();
await turns();
results.loaded = fresh();
results.listed = makeNode("Alpha #1").list();
results.from_the_cache = makeNode("(loading…)")();
results.saved_pick = makeNode("Alpha #1")();

failing = true;
app.settings.get("PixlStash.APIToken").onChange();
const broken = makeNode("(loading…)");
broken();
await turns();
results.failed = broken();
results.failed_list = broken.list();
results.none_through_a_failure = fresh();

failing = false;
app.settings.get("PixlStash.APIToken").onChange();
results.retrying = broken();
await turns();
results.recovered = broken();
const requests = [];
globalThis.fetch = async path => {
    requests.push(path);
    return { ok: true, json: async () => ({
        locations: [
            { kind: "location", name: "Beach", id: 2, picture_ids: [4, 5] },
            { kind: "location", name: "Park", id: 3, picture_ids: [6] },
        ],
        cast: [{ kind: "cast", name: "Sam", id: 8, headshot_ids: [10], body_ids: [11] }],
        outfits: [{ kind: "outfit", name: "Coat", id: 6, picture_ids: [12], character_id: 9 }],
    }) };
};
async function studio(kind, link, saved) {
    const type = { prototype: {} };
    await extension.beforeRegisterNodeDef(type, { name: "PixlStash" + kind + "Loader" });
    const node = Object.create(type.prototype);
    node.inputs = [{name: "pixlstash_project", link}];
    node.setDirtyCanvas = node.addWidget = () => {};
    node.widgets = ["studio_item", "angle"].map((name, i) => ({
        name, options: {}, value: saved?.[i] ?? "(loading…)",
    }));
    node.onNodeCreated();
    node.widgets.node = node;
    return node.widgets;
}
const [place, view] = await studio("Location", null);
place.options.values;
await turns();
results.places = place.options.values;
place.value = "Beach #2";
place.callback();
results.beach = view.options.values;
view.value = "Reverse #5";
place.value = "Park #3";
place.callback();
results.switched = [view.value, view.options.values];
app.graph.links[1] = {origin_id: 3, origin_slot: 0};
app.graph.getNodeById = () => ({
    outputs: [{name: "pixlstash_project"}],
    widgets: [{name: "pixlstash_project", value: "Film #12"}],
});
const [person, shot] = await studio("Cast", 1, ["Sam #8", "Body 1 #11"]);
shot.options.values;
await turns();
results.cast = [person.options.values, shot.options.values, shot.value];
results.requests = requests;

// Browse on a Picture Loader wired to a Studio loader's outputs.
const OUTPUTS = ["image", "mask", "pixlstash_project", "pixlstash_set", "pixlstash_character"];
const pictureType = { prototype: {} };
await extension.beforeRegisterNodeDef(pictureType, { name: "PixlStashPictureLoader" });
const nodes = {
    3: { outputs: [{name: "pixlstash_project"}],
         widgets: [{name: "pixlstash_project", value: "Film #12"}] },
};
app.graph.getNodeById = id => nodes[id];
async function browse(kind, card) {
    const studioNode = (await studio(kind, 1, [card, "— None —"])).node;
    studioNode.outputs = OUTPUTS.map(name => ({name}));
    nodes[4] = studioNode;
    const names = OUTPUTS.slice(2);
    names.forEach((name, i) => { app.graph.links[10 + i] = {origin_id: 4, origin_slot: 2 + i}; });
    const node = Object.create(pictureType.prototype);
    node.inputs = names.map((name, i) => ({name, link: 10 + i}));
    node.widgets = [{ name: "picture_ids", value: "" }];
    const buttons = [];
    node.addWidget = (type, name, value, callback) => buttons.push(callback);
    node.setDirtyCanvas = () => {};
    node.onNodeCreated();
    buttons.at(-1)();
    return globalThis.pickerFilters;
}
results.browse_outfit = await browse("Wardrobe", "Coat #6");
results.browse_cast = await browse("Cast", "Sam #8");
console.log(JSON.stringify(results));
"""

APP = r"""
const values = { "PixlStash.ServerURL": "http://example.test", "PixlStash.APIToken": "test-token" };
export const app = {
    extensions: [],
    settings: new Map(),
    registerExtension(extension) { this.extensions.push(extension); },
    ui: { settings: {
        addSetting(setting) { app.settings.set(setting.id, setting); },
        getSettingValue: (id, fallback) => values[id] ?? fallback,
    } },
    graph: { links: {}, setDirtyCanvas() {}, getNodeById: () => null },
};
"""

PICKER = r"""
export async function openPicker(node, widget, credentials, filters) {
    globalThis.pickerFilters = filters;
}
export async function updateNodePreviews() {}
"""


@unittest.skipUnless(shutil.which("node"), "needs node")
class DynamicComboTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            js = pathlib.Path(tmp, "web", "js")
            shutil.copytree(ROOT / "web" / "js", js)
            pathlib.Path(tmp, "package.json").write_text('{"type": "module"}')
            pathlib.Path(tmp, "scripts").mkdir()
            pathlib.Path(tmp, "scripts", "app.js").write_text(APP)
            (js / "driver.js").write_text(DRIVER)
            # Browse opens a DOM dialog; record what it was asked to filter by.
            (js / "picker.js").write_text(PICKER)
            done = subprocess.run(
                ["node", str(js / "driver.js")],
                capture_output=True,
                text=True,
                timeout=60,
            )
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.results = json.loads(done.stdout.strip().splitlines()[-1])

    def test_studio_angles_follow_the_item_and_saved_cast_selection(self):
        none = "— None —"
        self.assertEqual(self.results["places"], [none, "Beach #2", "Park #3"])
        self.assertEqual(self.results["beach"], [none, "Front #4", "Reverse #5"])
        self.assertEqual(self.results["switched"], [none, [none, "Front #6"]])
        self.assertEqual(
            self.results["cast"],
            [[none, "Sam #8"], [none, "Headshot 1 #10", "Body 1 #11"], "Body 1 #11"],
        )
        unfiltered, scoped = self.results["requests"]
        self.assertNotIn("project_id", unfiltered)
        self.assertIn("stills_only=true", unfiltered)
        self.assertIn("project_id=12", scoped)

    def test_browse_filters_by_a_wired_studio_card(self):
        # An outfit files under its wearer, a cast card under its person.
        self.assertEqual(
            self.results["browse_outfit"],
            {"projectId": "12", "setId": "6", "characterId": "9"},
        )
        self.assertEqual(
            self.results["browse_cast"],
            {"projectId": "12", "setId": "", "characterId": "8"},
        )

    def test_loading_is_shown_until_the_list_arrives(self):
        self.assertEqual(self.results["while_loading"], "(loading…)")

    def test_a_fresh_node_says_none_once_the_list_arrives(self):
        # The bug: it said "(loading…)" until something was picked by hand.
        self.assertEqual(self.results["loaded"], "— None —")
        self.assertEqual(self.results["from_the_cache"], "— None —")

    def test_the_list_is_none_then_the_server_s(self):
        self.assertEqual(self.results["listed"], ["— None —", "Alpha #1"])

    def test_a_real_pick_is_kept(self):
        self.assertEqual(self.results["saved_pick"], "Alpha #1")

    def test_a_failed_list_is_never_the_value_and_a_retry_clears_it(self):
        # The error line is in the list; the value is saved and sent with a
        # run, so it is not put there.
        self.assertEqual(self.results["failed"], "(loading…)")
        self.assertEqual(self.results["failed_list"], ["⚠ boom"])
        self.assertEqual(self.results["retrying"], "(loading…)")
        self.assertEqual(self.results["recovered"], "— None —")

    def test_none_is_not_overwritten_by_a_failure(self):
        self.assertEqual(self.results["none_through_a_failure"], "— None —")


if __name__ == "__main__":
    unittest.main()
