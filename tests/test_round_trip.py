"""The round trip with PixlStash: a workflow opened from it saves back to it.

``web/js/open_workflow.js`` opens a workflow as a saved file linked to its
PixlStash workflow, with its layout and a loader for people;
``web/js/save_workflow.js`` sends every save of that file back as the
workflow's next version and says what came of it.

What is pinned: which document opens and under what file name, that a layout
is used only when it converts to the graph PixlStash sent, where the loader
for people is wired, that the opener's own save is not sent, that only the
file PixlStash opened saves back, what a save sends and each outcome's toast,
that a copy made with *Save As* is unlinked, that a ComfyUI without the
save hook says so, and what the canvas shows of its link: *Save to PixlStash*
greyed out where there is none, and a sign on the file PixlStash opened. And the run
opened from PixlStash's Run popup (``web/js/open_run.js``): that it opens as
a file of its own and is saved as a new workflow, never over the one it came
from. A link from *Clone & edit* marks the canvas with the operation it is for
and tells the guide panel (``tests/test_guide_panel.py``); any other link takes
that mark off.

Run in Node against a stand-in for ComfyUI's ``app``, so this is skipped where
there is no ``node``.
"""

import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

AUTO = "auto:" + "a" * 64
OTHER = "manual:" + "b" * 32

DRIVER = r"""
import { app } from "../../scripts/app.js";
import { differsFrom, fileStem, keptPeopleLoader, placePeopleLoader, swapNodes, writeValues } from "./open_workflow.js";
import { saveToPixlStash } from "./save_workflow.js";
import { FILE_TAG, GUIDE_TAG, NEW_TAG, TAG, isUnsent, linkEvents, linkState, openings, quietly } from "./workflow_link.js";
import { refreshLinkBadge } from "./link_badge.js";
import "./open_run.js";

const [AUTO, OTHER] = JSON.parse(process.argv[2]);
const [opener, saver, signer, runOpener] = app.extensions;
const RUN = "d".repeat(32);
const results = {};
const turns = () => new Promise((resolve) => setTimeout(resolve, 20));
const LOADER = "PixlStashMultiAdapterLoader";

// --- a stand-in canvas ------------------------------------------------------

function makeNode(id, type, widgets = {}, inputs = [], mode = 0) {
    return {
        id, type, mode, pos: [10, 20], size: [200, 100],
        widgets: Object.entries(widgets).map(([name, value]) => ({ name, value })),
        inputs: inputs.map((name) => ({ name })),
        findInputSlot(name) { return this.inputs.findIndex((i) => i.name === name); },
        connect(slot, target, to) {
            app.wires.push([this.id, slot, target.id, typeof to === "number" ? target.inputs[to].name : to]);
        },
    };
}

function makeGraph(nodes) {
    return {
        nodes, arranged: 0, added: 0,
        getNodeById(id) { return nodes.find((n) => n.id === id) ?? null; },
        add(node) { node.id = 99 + this.added++; nodes.push(node); },
        arrange() { this.arranged++; },
        serialize() { return { serialized: nodes.map((n) => n.id), extra: { ...this.extra } }; },
    };
}

const chain = () => [
    makeNode(1, "CheckpointLoaderSimple", { ckpt_name: "a.safetensors" }),
    makeNode(3, "KSampler", { seed: 1, steps: 20 }, ["model", "positive"]),
    makeNode(6, "CLIPTextEncode", { text: "old words" }, ["clip"]),
];
const API = {
    1: { class_type: "CheckpointLoaderSimple", inputs: { ckpt_name: "a.safetensors" } },
    3: { class_type: "KSampler", inputs: { seed: 7, steps: 25, model: ["1", 0], positive: ["6", 0] } },
    6: { class_type: "CLIPTextEncode", inputs: { text: "new words", clip: ["1", 1] } },
};
const PLACE = {
    model: { node_id: "1", output: 0 },
    clip: { node_id: "1", output: 1 },
    rewires: [
        { node_id: "3", field: "model", type: "MODEL" },
        { node_id: "6", field: "clip", type: "CLIP" },
    ],
};

/**
 * What the canvas converts to, as far as these graphs go: API's wiring with
 * the canvas's own widget values, running nodes only, and the loader for
 * people (node 9) wired in after the checkpoint when the canvas has one.
 */
function convert(graph) {
    const output = {};
    for (const node of graph.nodes) {
        if (node.mode) continue;   // bypassed or muted: in no graph
        const wired = Object.entries(API[node.id]?.inputs ?? {}).filter(([, value]) => Array.isArray(value));
        const inputs = Object.fromEntries(wired);
        for (const widget of node.widgets) inputs[widget.name] = widget.value;
        output[node.id] = { class_type: node.type, inputs };
    }
    if (output[9]?.class_type === LOADER) {
        Object.assign(output[9].inputs, { model: ["1", 0], clip: ["1", 1] });
        output[3].inputs.model = ["9", 0];
        output[6].inputs.clip = ["9", 1];
    }
    return output;
}

/** ComfyUI, as far as the opener and the save hook reach into it. */
function comfy({ files = {}, open = [], hook = true, unsent = [] } = {}) {
    const toasts = [];
    const kept = new Map(unsent.map((path) => [`PixlStash.unsent:${path}`, "1"]));
    globalThis.localStorage = {
        getItem: (key) => kept.get(key) ?? null,
        setItem: (key, value) => kept.set(key, String(value)),
        removeItem: (key) => kept.delete(key),
    };
    const store = {
        activeWorkflow: null,
        openWorkflows: open,
        saved: [],
        closed: [],
        actions: [],
        getWorkflowByPath: (path) => files[path] ?? null,
        async closeWorkflow(wf) { this.closed.push(wf.path); },
        async saveWorkflow(wf) {
            // What reaches the file is the canvas as it stands.
            this.saved.push([wf.path, { ...app.rootGraph.extra }]);
            // As Pinia does: the listeners' `after` runs with the action's end.
            for (const listen of this.actions) {
                const afters = [];
                listen({ name: "saveWorkflow", args: [wf], after: (fn) => afters.push(fn) });
                afters.forEach((fn) => fn());
            }
        },
    };
    if (hook) store.$onAction = (listen) => store.actions.push(listen);
    app.wires = [];
    app.loads = [];
    app.ui = { settings: { getSettingValue: () => "example-token" } };
    app.extensionManager = { toast: { add: (t) => toasts.push([t.severity, t.detail]) }, workflow: store };
    const load = (how) => async (document, ...rest) => {
        // The last argument is a name, or the workflow file to load into.
        const into = how === "api" ? rest[0].replace(/\.json$/, "") : rest[2];
        const file = typeof into === "object" ? into : null;
        app.loads.push([how, file ? `into ${file.path}` : into]);
        const before = app.rootGraph;
        app.rootGraph = makeGraph(how === "editor" && document.canvas ? document.canvas() : chain());
        // A document's `extra` is the canvas's once it is loaded.
        if (how === "editor" && document.extra) app.rootGraph.extra = { ...document.extra };
        // A canvas serialised and loaded again is the same canvas.
        if (file) Object.assign(app.rootGraph, { nodes: before.nodes, extra: document.extra });
        store.activeWorkflow = file ?? { path: `workflows/${into}.json`, filename: into.split("/").pop(), isTemporary: true };
        return true;
    };
    app.loadApiJson = load("api");
    app.loadGraphData = load("editor");
    app.graphToPrompt = async () => ({ workflow: { nodes: [{ id: 1, type: "x" }] }, output: convert(app.rootGraph) });
    globalThis.LiteGraph = {
        createNode: (type) => makeNode(null, type, { show: "All adapters", adapter_sha256: "" }, ["model", "clip"]),
    };
    return { toasts, store, kept };
}

/** Open `key` from PixlStash, which answers `graph`; returns what was sent. */
async function openLink(key, graph, also = "") {
    const sent = [];
    globalThis.window = {
        location: { href: `http://comfy.test/?pixlstash_workflow=${key}${also}` },
        history: { replaceState(_state, _title, url) { globalThis.window.location.href = url; } },
    };
    globalThis.fetch = async (url, init) => {
        sent.push([String(url), init.method ?? "GET"]);
        return { ok: true, status: 200, json: async () => graph };
    };
    await opener.setup();
    await turns();
    return sent;
}

/** Open the run `run` of `key` from the Run popup; returns what was sent. */
async function openRun(run, key, graph) {
    const sent = [];
    let address = null;
    globalThis.window = {
        location: { href: `http://comfy.test/?pixlstash_run=${run}&pixlstash_of=${key}` },
        history: { replaceState(_state, _title, url) { address = url; } },
    };
    globalThis.fetch = async (url, init) => {
        sent.push([String(url), init.method ?? "GET"]);
        return { ok: true, status: 200, json: async () => graph };
    };
    // The workflow's own opener reads the same address, and finds nothing.
    await opener.setup();
    await runOpener.setup();
    await turns();
    return { sent, address };
}

const loaders = (graph) => graph.nodes.filter((n) => n.type === LOADER);
const valueOf = (node, name) => node.widgets.find((w) => w.name === name).value;

// --- opening ----------------------------------------------------------------

{
    // Never saved from ComfyUI: the runnable graph, arranged, with the loader.
    const { toasts, store } = comfy();
    await saver.setup();
    const sent = await openLink(AUTO, { name: "Portrait: v2", workflow: API, version: 3, waiting_applied: true, people_loader: PLACE });
    const graph = app.rootGraph;
    const opening = openings.get("workflows/pixlstash/Portrait v2.json");
    results.opened = {
        sent, toasts, loads: app.loads, wires: app.wires,
        show: valueOf(loaders(graph)[0], "show"),
        arranged: graph.arranged, saved: store.saved,
        opening: { ...opening, opening: /^[0-9a-f]{32}$/.test(opening?.opening ?? "") },
    };
}
{
    // Saved from ComfyUI before: the layout, the values of now, its own loader kept.
    const { toasts, store } = comfy();
    const kept = makeNode(9, LOADER, { show: "People who fit", adapter_sha256: "" });
    const editor = { canvas: () => [...chain(), kept] };
    await openLink(AUTO, { name: "Laid out", workflow: API, editor, people_loader: PLACE });
    const graph = app.rootGraph;
    results.laid_out = {
        toasts, loads: app.loads, wires: app.wires, arranged: graph.arranged,
        saved: store.saved.map(([path]) => path), loaders: loaders(graph).length,
        steps: valueOf(graph.getNodeById(3), "steps"), text: valueOf(graph.getNodeById(6), "text"),
    };
}
{
    // A draft (PixlStash #2000): no graph, its template opens as it is.
    const { toasts, store } = comfy();
    const editor = { nodes: [], extra: { pixlstash_workflow_id: OTHER }, canvas: () => chain() };
    const sent = await openLink(OTHER, { name: "Template", workflow: null, draft: true, editor, version: 1, people_loader: PLACE });
    const opening = openings.get("workflows/pixlstash/Template.json");
    results.draft = {
        sent, toasts, loads: app.loads, wires: app.wires, saved: store.saved,
        loaders: loaders(app.rootGraph).length, version: opening?.version ?? null,
    };
}
{
    // A PixlStash that answers a draft with no document to open: said, nothing opened.
    const { toasts } = comfy();
    await openLink(OTHER, { name: "Template", workflow: null, draft: true, detail: "It is a draft." });
    results.draft_without_editor = { toasts, loads: app.loads };
}
// A layout that is not of the graph PixlStash sent is not used, whatever it is.
const refused = {
    // Another graph altogether: a node the workflow does not have.
    another_graph: () => [...chain(), makeNode(40, "LoraLoader", { lora_name: "x.safetensors" })],
    // A loader for people that still holds somebody: PixlStash stores none.
    somebody_picked: () => [...chain(), makeNode(9, LOADER, { show: "People who fit", adapter_sha256: "f".repeat(64) })],
    // A layout ComfyUI throws on: it costs the layout, not the open.
    throws: () => { throw new Error("unsupported document"); },
    // A value this could not write over the layout: the widget is not there.
    value_not_written: () => chain().map((n) => (n.id === 3 ? makeNode(3, "KSampler", { seed: 1 }, ["model", "positive"]) : n)),
};
for (const [name, canvas] of Object.entries(refused)) {
    const { toasts } = comfy();
    await openLink(AUTO, { name: "Not it", workflow: API, editor: { canvas } });
    results[`layout_${name}`] = { toasts, loads: app.loads, nodes: app.rootGraph.nodes.map((n) => n.id) };
}
{
    // The owner's own bypassed loader is in no graph either, and is theirs.
    const { toasts } = comfy();
    const theirs = makeNode(9, LOADER, { show: "People who fit", adapter_sha256: "e".repeat(64) }, [], 4);
    await openLink(AUTO, { name: "Bypassed", workflow: API, editor: { canvas: () => [...chain(), theirs] }, people_loader: PLACE });
    results.bypassed_loader = {
        toasts, loads: app.loads, kept: valueOf(theirs, "adapter_sha256"),
        loaders: loaders(app.rootGraph).length, wires: app.wires.length,
    };
}
{
    // PixlStash cannot place the loader, nor is there a model on the canvas to
    // put it after: said, and the canvas left as it is.
    const { toasts } = comfy();
    await openLink(AUTO, { name: "Two models", workflow: API, people_loader: { reason: "It loads two models." } });
    results.unplaceable = { toasts, wires: app.wires, nodes: app.rootGraph.nodes.length };
}
{
    // A graph out of a subgraph: PixlStash names its nodes "75:70", and
    // ComfyUI's API loader puts them on the canvas as "75_70".
    const { toasts } = comfy();
    const graph = makeGraph([
        makeNode("75_70", "UNETLoader"),
        makeNode("75_63", "CFGGuider", {}, ["model"]),
    ]);
    const placed = placePeopleLoader(graph, {
        model: { node_id: "75:70", output: 0 },
        clip: null,
        rewires: [{ node_id: "75:63", field: "model", type: "MODEL" }],
    });
    results.renamed = { toasts, placed: !!placed, wires: app.wires };
}
// The same model loaded twice, each copy with a sampler of its own.
const copies = () => makeGraph([
    makeNode(1, "UNETLoader"), makeNode(2, "CLIPLoader"),
    makeNode(3, "KSampler", {}, ["model"]), makeNode(4, "CLIPTextEncode", {}, ["clip"]),
    makeNode(11, "UNETLoader"), makeNode(13, "KSampler", {}, ["model"]),
]);
// As PixlStash sends several places: no `model`, and a `reason` only a node
// from before `places` shows.
const TWICE = {
    model: null, clip: null, rewires: [], reason: "it loads the same model 2 times.",
    places: [
        {
            model: { node_id: "1", output: 0 },
            clip: { node_id: "2", output: 0 },
            rewires: [{ node_id: "3", field: "model", type: "MODEL" }, { node_id: "4", field: "clip", type: "CLIP" }],
        },
        { model: { node_id: "11", output: 0 }, clip: null, rewires: [{ node_id: "13", field: "model", type: "MODEL" }] },
    ],
};
{
    // A loader after every copy: one after the first only would leave the
    // second sampler running without the person.
    const { toasts } = comfy();
    const graph = copies();
    const placed = placePeopleLoader(graph, TWICE);
    results.copies = {
        toasts, placed: placed?.id, wires: app.wires,
        shows: loaders(graph).map((n) => valueOf(n, "show")),
    };
}
{
    // The model and its CLIP loaded inside a subgraph (node 48), the model read
    // inside it and the CLIP past its output: the loader goes in the subgraph,
    // and what read the two sources reads the loader, the subgraph's output too.
    const { toasts } = comfy();
    const OUT = "-20";
    const inner = { links: new Map(), nodes: [], nextLink: 1 };
    const wire = (from, slot, to, input) => {
        const link = { id: inner.nextLink++, origin_id: from, origin_slot: slot, target_id: to, target_slot: input };
        for (const [id, old] of inner.links) {
            if (String(old.target_id) === String(to) && old.target_slot === input) inner.links.delete(id);
        }
        inner.links.set(link.id, link);
    };
    const node = (id, type, inputs, outputs) => ({
        id, type, pos: [0, 0], inputs: inputs.map((name) => ({ name })), outputs: outputs.map((name) => ({ name })),
        widgets: type === LOADER ? [{ name: "show", value: "" }] : [],
        findInputSlot(name) { return this.inputs.findIndex((i) => i.name === name); },
        connect(slot, target, to) { wire(this.id, slot, target.id, typeof to === "number" ? to : target.findInputSlot(to)); },
    });
    Object.assign(inner, {
        getNodeById(id) { return this.nodes.find((n) => String(n.id) === String(id)) ?? null; },
        add(n) { n.id ??= "99"; this.nodes.push(n); },
        outputNode: { id: OUT, slots: [0, 1].map((at) => ({
            connect(output, n) { wire(n.id, n.outputs.indexOf(output), OUT, at); },
        })) },
    });
    inner.nodes.push(node("12", "UNETLoader", [], ["MODEL"]), node("10", "CLIPLoader", [], ["CLIP"]),
        node("20", "LoraLoaderModelOnly", ["model"], ["MODEL"]));
    wire("12", 0, "20", 0);
    wire("20", 0, OUT, 0);
    wire("10", 0, OUT, 1);
    // A dangling wire, to a node no longer there: left as it is.
    wire("10", 0, "77", 0);
    // Used twice (48 and 49): one definition, so one loader for both copies.
    const root = makeGraph([
        { id: 48, type: "a-subgraph", subgraph: inner },
        { id: 49, type: "a-subgraph", subgraph: inner },
        makeNode(7, "CLIPTextEncode", {}, ["clip"]),
    ]);
    const lite = { createNode: (type) => ({ ...node(undefined, type, ["model", "clip"], ["MODEL", "CLIP"]) }) };
    const copy = (at) => ({
        model: { node_id: `${at}:12`, output: 0 },
        clip: { node_id: `${at}:10`, output: 0 },
        rewires: [{ node_id: `${at}:20`, field: "model", type: "MODEL" }, { node_id: "7", field: "clip", type: "CLIP" }],
    });
    const placed = placePeopleLoader(root, { places: [copy(48), copy(49)] }, lite);
    results.inside_subgraph = {
        toasts, placed: placed?.id, root: root.nodes.length, loaders: loaders(inner).length,
        inner: [...inner.links.values()].map((l) => [l.origin_id, l.origin_slot, l.target_id, l.target_slot]).sort(),
    };
}
{
    // A loader two subgraphs down (instance 1, then 75): the graph's own when
    // the graph names it "1:75:4", else the one a kept layout left there.
    const SHOW = "People who fit";
    const loader = { id: 4, type: LOADER, mode: 0, widgets: [{ name: "show", value: SHOW }] };
    const inner = { nodes: [loader] };
    const middle = { nodes: [{ id: 75, subgraph: inner }] };
    const root = { nodes: [{ id: 1, subgraph: middle }], subgraphs: new Map([["a", middle], ["b", inner]]) };
    results.kept_nested = {
        kept: keptPeopleLoader(root, { 3: {} })?.id ?? null,
        own: keptPeopleLoader(root, { "1:75:4": {} })?.id ?? null,
        // Its own id at the root says nothing about it.
        rootKey: keptPeopleLoader(root, { 4: {} })?.id ?? null,
    };
}
{
    // A copy the canvas cannot be rewired at: no loader at all, not one of two.
    const { toasts } = comfy();
    const graph = copies();
    const lost = { ...TWICE.places[1], rewires: [{ node_id: "14", field: "model", type: "MODEL" }] };
    const placed = placePeopleLoader(graph, { ...TWICE, places: [TWICE.places[0], lost] });
    results.copy_lost = { toasts, placed, wires: app.wires, nodes: graph.nodes.length };
}
{
    // A base model and its refiner: PixlStash sends only why it could not
    // choose, and a loader goes after each model the canvas loads. Not after
    // a LoRA loader (it reads a model), a muted checkpoint, or a model nothing
    // reads; and a bypassed sampler keeps reading the checkpoint.
    const { toasts } = comfy();
    const typed = (node, inputs, outputs = []) => {
        node.inputs.forEach((input, at) => { input.type = inputs[at]; });
        node.outputs = outputs.map((type) => ({ type, links: [] }));
        return node;
    };
    const checkpoint = (id, mode = 0) =>
        typed(makeNode(id, "CheckpointLoaderSimple", {}, [], mode), [], ["MODEL", "CLIP", "VAE"]);
    const graph = makeGraph([
        checkpoint(4), typed(makeNode(7, "LoraLoader", {}, ["model"]), ["MODEL"], ["MODEL"]),
        typed(makeNode(5, "KSamplerAdvanced", {}, ["model"]), ["MODEL"]),
        typed(makeNode(6, "CLIPTextEncode", {}, ["clip"]), ["CLIP"]),
        checkpoint(12), typed(makeNode(15, "KSamplerAdvanced", {}, ["model"]), ["MODEL"]),
        typed(makeNode(16, "CLIPTextEncode", {}, ["clip"]), ["CLIP"]),
        typed(makeNode(17, "KSampler", {}, ["model"], 4), ["MODEL"]),
        checkpoint(20),
        checkpoint(30, 2), typed(makeNode(31, "KSampler", {}, ["model"]), ["MODEL"]),
    ]);
    graph.links = new Map([[4, 0, 7], [4, 1, 6], [7, 0, 5], [12, 0, 15], [12, 1, 16], [12, 0, 17], [30, 0, 31]]
        .map(([origin_id, origin_slot, target_id], id) => [id, { origin_id, origin_slot, target_id, target_slot: 0 }]));
    const placed = placePeopleLoader(graph, { reason: "This workflow loads 2 models." });
    results.base_and_refiner = { toasts: [...toasts], placed: placed?.id, wires: [...app.wires], loaders: loaders(graph).length };
    // Without PixlStash's word that somebody could go in, none more goes on.
    results.no_place = placePeopleLoader(graph, undefined) === null && loaders(graph).length;
}
{
    // An extension that wraps the API loader and drops its promise (rgthree
    // does): the await is over with the canvas cleared and no node on it yet.
    const { toasts, store } = comfy();
    const load = app.loadApiJson;
    app.loadApiJson = async (...args) => {
        app.rootGraph = makeGraph([]);
        setTimeout(() => load(...args), 60);
    };
    await openLink(AUTO, { name: "Late", workflow: API, people_loader: PLACE });
    await new Promise((resolve) => setTimeout(resolve, 250));
    results.dropped_promise = { toasts, wires: app.wires.length, saved: store.saved.map(([path]) => path) };
}
{
    // Nobody has a LoRA: no loader, and nothing said about it.
    const { toasts } = comfy();
    await openLink(AUTO, { name: "Nobody", workflow: API, people_loader: null });
    results.nobody = { toasts, nodes: app.rootGraph.nodes.length };
}
{
    // A graph rebuilt from a stored recipe: no seed, and models PixlStash
    // forgot. Said together, before the first queue fails unexplained.
    const { toasts } = comfy();
    await openLink(AUTO, { name: "Recipe", workflow: API, seedless: true, forgotten: 3 });
    results.rebuilt = { toasts };
}
const tagged = (path, key) => ({ path, content: JSON.stringify({ extra: { [TAG]: key } }) });
{
    // A run from the Run popup: a file of its own although the workflow's is
    // there, and open with unsaved changes, and marked to save as new.
    const mine = tagged("workflows/pixlstash/Portrait.json", AUTO);
    const tab = { path: mine.path, isModified: true, activeState: { extra: { [TAG]: AUTO } } };
    const { toasts, store } = comfy({ files: { [mine.path]: mine }, open: [tab] });
    await saver.setup();
    const { sent, address } = await openRun(RUN, AUTO, { name: "Portrait", workflow: API, version: 3 });
    results.run_opened = { sent, address, toasts, loads: app.loads, saved: store.saved, closed: store.closed };
}
{
    // The file of a run opened earlier is not the workflow's own file, and
    // its unsaved tab is not the workflow's: neither stops the workflow opening.
    const extra = { [TAG]: AUTO, [NEW_TAG]: true };
    const run = { path: "workflows/pixlstash/Kept.json", content: JSON.stringify({ extra }) };
    const tab = { path: run.path, isModified: true, activeState: { extra } };
    const { toasts } = comfy({ files: { [run.path]: run }, open: [tab] });
    await openLink(AUTO, { name: "Kept", workflow: API });
    results.run_file_is_nobodys = { toasts, loads: app.loads };
}
{
    // The layout kept from a run's first save can still carry the mark. The
    // workflow it belongs to is not a run: it saves over itself.
    const { store } = comfy();
    const editor = { canvas: () => chain(), extra: { [NEW_TAG]: true, ds: 1 } };
    await openLink(AUTO, { name: "Was a run", workflow: API, editor });
    results.layout_from_a_run = { loads: app.loads, saved: store.saved };
}
{
    // Not what PixlStash holds a run as: nothing is asked for.
    const { toasts } = comfy();
    const { sent } = await openRun("../x", AUTO, { name: "No", workflow: API });
    results.not_a_run = { toasts, sent, loads: app.loads };
}
{
    // The name is another workflow's file: left alone. This workflow's own,
    // open in a tab from an earlier time, is loaded into and saved over.
    const theirs = tagged("workflows/pixlstash/Same.json", OTHER);
    const mine = tagged("workflows/pixlstash/Same (2).json", AUTO);
    const { store } = comfy({ files: { [theirs.path]: theirs, [mine.path]: mine }, open: [mine] });
    await saver.setup();
    const sent = await openLink(AUTO, { name: "Same", workflow: API, version: 2 });
    results.same_name = {
        loads: app.loads, saved: store.saved, closed: store.closed, sent: sent.length,
        version: openings.get(mine.path)?.version,
    };
}
{
    // A file the store has not listed yet (made since it last read the
    // folder): the folder is read again before it is taken for no file.
    const mine = tagged("workflows/pixlstash/Late.json", AUTO);
    const files = {};
    const { store } = comfy({ files });
    store.syncWorkflows = async () => { files[mine.path] = mine; };
    await openLink(AUTO, { name: "Late", workflow: API });
    results.unlisted_file = { loads: app.loads, saved: store.saved.map(([path]) => path) };
}
{
    // Its file holds a save PixlStash never received: the only copy of it,
    // left as it is while the workflow opens beside it.
    const mine = tagged("workflows/pixlstash/Unsent.json", AUTO);
    const { toasts, store } = comfy({ files: { [mine.path]: mine }, unsent: [mine.path] });
    await openLink(AUTO, { name: "Unsent", workflow: API });
    results.unsent_file = { toasts, loads: app.loads, saved: store.saved.map(([path]) => path), closed: store.closed };
}
{
    // Open here already, with changes nobody saved: left open as it is, and
    // the workflow opens beside it.
    const busy = { ...tagged("workflows/pixlstash/Busy.json", AUTO), isModified: true };
    const { toasts, store } = comfy({ files: { [busy.path]: busy }, open: [busy] });
    await openLink(AUTO, { name: "Busy", workflow: API });
    results.unsaved_tab = { toasts, loads: app.loads, saved: store.saved.map(([path]) => path), closed: store.closed };
}
{
    // Opened again with that copy still unsaved: the one beside it is this
    // workflow's own clean file, and is opened over rather than a third made.
    const busy = { ...tagged("workflows/pixlstash/Busy.json", AUTO), isModified: true };
    const beside = tagged("workflows/pixlstash/Busy (2).json", AUTO);
    const { toasts, store } = comfy({ files: { [busy.path]: busy, [beside.path]: beside }, open: [busy, beside] });
    await openLink(AUTO, { name: "Busy", workflow: API });
    results.unsaved_tab_again = { toasts, loads: app.loads, saved: store.saved.map(([path]) => path) };
}
{
    // The copy left unsaved was read at version 3, in an earlier page. The
    // one opened beside it is saved first, as version 4; the old copy saved
    // after it still says it was read at 3, so PixlStash can say it replaced
    // a newer version.
    const old = { ...tagged("workflows/pixlstash/Twice.json", AUTO), filename: "Twice", isModified: true };
    const { toasts, store, kept } = comfy({ files: { [old.path]: old }, open: [old] });
    kept.set(`PixlStash.read:${old.path}`, "3");
    await saver.setup();
    await openLink(AUTO, { name: "Twice", workflow: API, version: 3 });
    const sent = [];
    let reply = { version: 4 };
    globalThis.fetch = async (url, init) => {
        sent.push(JSON.parse(init.body));
        return { ok: true, status: 200, json: async () => reply };
    };
    const beside = store.activeWorkflow;
    await saveToPixlStash(beside);
    // Over to the old copy, whose canvas is linked to its own file.
    store.activeWorkflow = old;
    app.rootGraph = makeGraph(chain());
    app.rootGraph.extra = { [TAG]: AUTO, [FILE_TAG]: old.path };
    reply = { version: 5, replaced_newer: true };
    await saveToPixlStash(old);
    results.old_copy_saved_last = {
        toasts, beside: beside.path, read: sent.map((body) => body.read_version),
        stored: Object.fromEntries([...kept].filter(([k]) => k.startsWith("PixlStash.read:"))),
    };
}
{
    // A store that cannot be asked for files: the tab stays unsaved, and says so.
    const { toasts, store } = comfy();
    delete store.getWorkflowByPath;
    await openLink(AUTO, { name: "Old", workflow: API });
    results.no_file = { toasts, loads: app.loads, saved: store.saved, file: app.rootGraph.extra[FILE_TAG] ?? null };
}
{
    // ComfyUI will not load the canvas into the file's tab: nothing is
    // written, and the built tab is left untagged rather than pointing at a
    // file that was never written.
    const mine = tagged("workflows/pixlstash/Bad.json", AUTO);
    const { toasts, store } = comfy({ files: { [mine.path]: mine }, open: [mine] });
    app.loadGraphData = async () => false;
    await openLink(AUTO, { name: "Bad", workflow: API });
    results.load_refused = {
        toasts, saved: store.saved.map(([path]) => path),
        file: app.rootGraph.extra[FILE_TAG] ?? null,
    };
}
{
    // No store to save a file with: the tab is still named from the workflow
    // name, sanitised as a file name would be, not the raw server string.
    const { store } = comfy();
    delete store.getWorkflowByPath;
    await openLink(AUTO, { name: "a/b: c?", workflow: API });
    results.no_file_name = { loads: app.loads };
}
// Windows refuses these as file names whatever the extension, case aside.
results.stems = ["a/b: c?", " . ", "Fine name", "CON", "nul", "LPT1", "console"].map(fileStem);
results.differs = {
    same: differsFrom(convert(makeGraph(chain().map((n) => { n.widgets.forEach((w) => { if (w.name in API[n.id].inputs) w.value = API[n.id].inputs[w.name]; }); return n; }))), API),
    rewired: differsFrom({ ...API, 6: { class_type: "CLIPTextEncode", inputs: { text: "new words", clip: ["3", 1] } } }, API),
    extra_link: differsFrom({ ...API, 6: { class_type: "CLIPTextEncode", inputs: { text: ["1", 2], clip: ["1", 1] } } }, API),
    another_class: differsFrom({ ...API, 1: { class_type: "UNETLoader", inputs: { ckpt_name: "a.safetensors" } } }, API),
    float_noise: differsFrom({ 1: { class_type: "x", inputs: { cfg: 0.1 + 0.2 } } }, { 1: { class_type: "x", inputs: { cfg: 0.3 } } }),
    // A seed is a whole number, however large: a neighbour is another seed.
    near_seed: differsFrom({ 1: { class_type: "x", inputs: { seed: 1e15 + 1000 } } }, { 1: { class_type: "x", inputs: { seed: 1e15 } } }),
    same_seed: differsFrom({ 1: { class_type: "x", inputs: { seed: 1e15 } } }, { 1: { class_type: "x", inputs: { seed: 1e15 } } }),
    canvas_only_value: differsFrom({ 1: { class_type: "x", inputs: { cfg: 7, control_after_generate: "fixed" } } }, { 1: { class_type: "x", inputs: { cfg: 7 } } }),
};

// --- saving -----------------------------------------------------------------

const PATH = "workflows/pixlstash/Portrait.json";

/** Saves of a canvas linked to `key`, answered by `reply`. */
async function save({ key = AUTO, file = PATH, path = PATH, reply = { version: 4 }, status = 200, opened, prompt, offline = false, wf, byHand = false, times = 1, during, asNew = false } = {}) {
    const { toasts, store, kept } = comfy();
    const active = { path, filename: "Portrait", isTemporary: false };
    store.activeWorkflow = active;
    app.rootGraph = { extra: { ...(key ? { [TAG]: key } : {}), ...(file ? { [FILE_TAG]: file } : {}), ...(asNew ? { [NEW_TAG]: true } : {}) } };
    const canvas = app.rootGraph;
    app.graphToPrompt = prompt ?? (async () => ({ workflow: { nodes: [{ id: 1, type: "x" }] }, output: { 1: {} } }));
    openings.clear();
    if (opened) openings.set(PATH, opened);
    const sent = [];
    globalThis.fetch = async (url, init) => {
        if (offline) throw new Error("fetch failed");
        sent.push({ url, method: init.method, auth: init.headers.Authorization, body: JSON.parse(init.body) });
        during?.(store);
        return { ok: status < 400, status, json: async () => reply };
    };
    for (let n = 0; n < times; n++) await saveToPixlStash(wf === undefined ? active : wf, { byHand });
    return { sent, toasts, saved: store.saved.map(([path]) => path), tag: canvas.extra[TAG], marked: NEW_TAG in canvas.extra, opening: openings.get(PATH), unsent: isUnsent(PATH), stored: [...kept.keys()] };
}

results.saved = await save({ opened: { version: 3, waiting: true, opening: "c".repeat(32) }, times: 2 });
results.new_workflow = await save({ reply: { new_workflow: true, workflow_id: OTHER, name: "Portrait (new checkpoint)", version: 1 } });
results.new_workflow_after_a_switch = await save({
    reply: { new_workflow: true, workflow_id: OTHER, name: "Portrait (new checkpoint)", version: 1 },
    during: (store) => { store.activeWorkflow = { path: "workflows/Else.json", filename: "Else" }; },
});
// A run opened from the Run popup: the first save makes the new workflow, and
// the save after it is a version of that one.
const FROM_A_RUN = { new_workflow: true, workflow_id: OTHER, name: "Portrait (from a run)", version: 1 };
results.run_saved = await save({
    asNew: true, reply: FROM_A_RUN, times: 2,
    prompt: async () => ({ workflow: { nodes: [], extra: { ...app.rootGraph.extra, ds: 1 } }, output: { 1: {} } }),
});
results.run_saved_after_a_switch = await save({
    asNew: true, reply: FROM_A_RUN,
    during: (store) => { store.activeWorkflow = { path: "workflows/Else.json", filename: "Else" }; },
});
// A ComfyUI updated and not restarted: this script, and no route for it yet.
results.run_saved_before_a_restart = await save({ asNew: true, status: 404, reply: {} });
// PixlStash's own 404 through the proxy is another thing: the workflow is gone.
// (Its own file: a sentence already said of a file is not said again.)
const GONE = "workflows/pixlstash/Gone.json";
results.run_of_a_workflow_that_is_gone = await save({ asNew: true, status: 404, reply: { error: "Unknown workflow." }, file: GONE, path: GONE });
results.replaced_newer = await save({ reply: { version: 6, replaced_newer: true } });
results.offline = await save({ offline: true, times: 2 });
// A by-hand send that fails made no ComfyUI save, so the file must not be
// left looking like one PixlStash never got.
results.offline_by_hand = await save({ offline: true, byHand: true });
results.will_not_convert = await save({ prompt: async () => { throw new Error("no node Foo"); } });
results.unknown_workflow = await save({ status: 404, reply: { error: "Unknown workflow." } });
results.refused = await save({ status: 413, reply: { error: "Too large" } });
results.people_only = await save({ reply: { version: 4, unchanged: true, left_out: [{ class_type: LOADER }] }, times: 2 });
results.unchanged = await save({ reply: { version: 4, unchanged: true } });
results.unchanged_by_hand = await save({ reply: { version: 4, unchanged: true }, byHand: true });
results.persons_lora = await save({ reply: { version: 5, left_out: [{ class_type: "LoraLoader", lora: "Anna v2", people: ["Anna"] }] }, times: 2 });
results.not_linked = await save({ key: null, file: null });
results.not_linked_by_hand = await save({ key: null, file: null, byHand: true });
// The id without being the file PixlStash opened: a duplicated tab, a
// picture dragged back in, a file renamed or handed over.
results.not_the_file = await save({ file: "workflows/pixlstash/Another.json", times: 2 });
results.no_file_tag = await save({ file: null, path: "workflows/Dragged in.json" });
results.not_the_file_by_hand = await save({ file: null, byHand: true });
results.another_tab = await save({ wf: { path: "workflows/pixlstash/Other.json", filename: "Other", content: JSON.stringify({ extra: { [TAG]: OTHER } }) } });
// The same of the file PixlStash opened (a background tab closed with Save):
// ComfyUI wrote it and PixlStash never got it, so it must not be opened over.
const BEHIND = "workflows/pixlstash/Behind.json";
results.opened_file_behind_another_tab = await save({ wf: { path: BEHIND, filename: "Behind", content: JSON.stringify({ extra: { [TAG]: OTHER, [FILE_TAG]: BEHIND } }) } });
// The reader switched tabs while the canvas was being converted.
results.switched_while_converting = await save({
    prompt: async () => {
        app.extensionManager.workflow.activeWorkflow = { path: "workflows/Else.json", filename: "Else" };
        return { workflow: {}, output: {} };
    },
});

// --- the hook ---------------------------------------------------------------

{
    const { toasts, store } = comfy();
    await saver.setup();
    const active = { path: PATH, filename: "Portrait" };
    store.activeWorkflow = active;
    app.rootGraph = { extra: { [TAG]: AUTO, [FILE_TAG]: PATH } };
    let sends = 0;
    app.graphToPrompt = async () => ({ workflow: { nodes: [] }, output: { 1: {} } });
    globalThis.fetch = async () => { sends++; return { ok: true, status: 200, json: async () => ({ version: 2 }) }; };
    await store.saveWorkflow(active);
    await turns();
    const afterSave = sends;
    await quietly(active, () => store.saveWorkflow(active));
    await turns();
    const afterQuiet = sends;
    // A save of this file that ends while the pack is saving ANOTHER is sent.
    await quietly({ path: "workflows/pixlstash/Else.json" }, () => store.saveWorkflow(active));
    await turns();

    // Save As: the copy ComfyUI makes carries the link until it is taken off.
    const copy = { content: JSON.stringify({ extra: { [TAG]: AUTO, [FILE_TAG]: PATH, [NEW_TAG]: true, ds: 1 } }) };
    copy.originalContent = copy.content;
    for (const listen of store.actions) {
        const afters = [];
        listen({ name: "saveAs", args: [active, "workflows/Copy.json"], after: (fn) => afters.push(fn) });
        afters.forEach((fn) => fn(copy));
    }
    results.hook = { afterSave, afterQuiet, afterOthersQuiet: sends, copy: JSON.parse(copy.content), same: copy.content === copy.originalContent, toasts };
}
{
    const { toasts } = comfy({ hook: false });
    await saver.setup();
    await saver.setup();
    results.no_hook = { toasts, commands: saver.commands.map((c) => c.label), menu: saver.menuCommands };
}

// --- what the canvas shows of its link ---------------------------------------

/** The canvas as `extra` on the tab at `path`. */
function canvas(store, extra, path) {
    app.rootGraph = { extra };
    store.activeWorkflow = { path, filename: "Portrait" };
}
const LINKED = { [TAG]: AUTO, [FILE_TAG]: PATH };
{
    const { store } = comfy();
    // Pinia's registry and ComfyUI's menu store, as far as the pack reaches.
    const item = { comfyCommand: { id: "PixlStash.SaveWorkflow" } };
    const other = { comfyCommand: { id: "PixlStash.ConvertWorkflow" } };
    store._p = { _s: new Map([["menuItem", { menuItems: [{ label: "File", items: [] }, { label: "PixlStash", items: [item, other] }] }]]) };
    await saver.setup();
    const at = (extra, path) => {
        canvas(store, extra, path);
        return { state: linkState(), greyed: item.disabled() };
    };
    results.link = {
        none: at({}, PATH),
        linked: at(LINKED, PATH),
        copy: at(LINKED, "workflows/Copy.json"),
        no_file_tag: at({ [TAG]: AUTO }, PATH),
        // A run from the Run popup, on its own file: saved as a new workflow.
        run: at({ ...LINKED, [NEW_TAG]: true }, PATH),
        other_item_untouched: !("disabled" in other),
    };
}
{
    // The page, as far as the sign reaches into it.
    const element = () => ({
        style: {}, kids: [], isConnected: false,
        append(...kids) { this.kids.push(...kids); kids.forEach((k) => { if (typeof k === "object") k.isConnected = true; }); },
    });
    const panel = element();
    const made = [];
    globalThis.document = {
        body: element(),
        createElement: () => { const el = element(); made.push(el); return el; },
        querySelector: (selector) => (selector === ".graph-canvas-panel" ? panel : null),
    };
    const { store } = comfy();
    await signer.setup();
    const shown = () => (made.length ? made[0].style.display : "never made");
    const steps = {};
    canvas(store, {}, PATH);
    refreshLinkBadge();
    steps.not_linked = shown();
    canvas(store, LINKED, PATH);
    refreshLinkBadge();
    steps.linked = shown();
    steps.says = made[0].kids.filter((k) => typeof k === "string");
    steps.in_the_canvas_panel = panel.kids.includes(made[0]);
    // At the foot of the canvas, out of the way of the graph.
    steps.at_the_foot = /(^|;)bottom:8px;/.test(made[0].style.cssText) && !/(^|;)top:/.test(made[0].style.cssText);
    canvas(store, LINKED, "workflows/Copy.json");
    refreshLinkBadge();
    steps.a_copy = shown();
    // A run from the Run popup, on its own file: its save is a new workflow.
    canvas(store, { ...LINKED, [NEW_TAG]: true }, PATH);
    refreshLinkBadge();
    steps.a_run = shown();
    // An action of ComfyUI's workflow store (here: back to the tab) keeps it.
    canvas(store, LINKED, PATH);
    for (const listen of store.actions) {
        const afters = [];
        listen({ name: "openWorkflow", args: [], after: (fn) => afters.push(fn), onError() {} });
        afters.forEach((fn) => fn());
    }
    steps.after_a_store_action = shown();
    // A graph load does too.
    canvas(store, {}, PATH);
    signer.afterConfigureGraph();
    steps.after_a_graph_load = shown();
    // ComfyUI rebuilt the panel and took the sign with it.
    made[0].isConnected = false;
    canvas(store, LINKED, PATH);
    refreshLinkBadge();
    steps.put_back = made[0].isConnected && panel.kids.filter((k) => k === made[0]).length === 2;
    results.sign = steps;
}
{
    // A layout saved with stock nodes, opened on a graph that has this pack's
    // in their place: each is replaced where it stands, wired as it was.
    const SLOTS = {
        CheckpointLoaderSimple: [[], ["MODEL", "CLIP", "VAE"]],
        PixlStashCheckpointLoader: [[], ["MODEL", "CLIP", "VAE"]],
        LoraLoader: [["model", "clip"], ["MODEL", "CLIP"]],
        PixlStashAdapterLoader: [["model", "clip", "pixlstash_set"], ["MODEL", "CLIP", "STRING"]],
        CLIPTextEncode: [["clip"], ["CONDITIONING"]],
        VAEDecode: [["samples", "vae"], ["IMAGE"]],
        SaveImage: [["images"], []],
        PixlStashPictureSaver: [["images", "pixlstash_set"], ["STRING"]],
        // A node of another shape: no input by the name the old one read.
        OtherSaver: [["frames"], []],
    };
    const links = new Map();
    let nextLink = 1;
    const linked = (id, type, title) => ({
        id, type, title: title ?? `Load ${type}`, constructor: { title: `Load ${type}` }, mode: 0,
        pos: [id * 10, 7], size: [type.startsWith("PixlStash") ? 260 : 320, 80],
        inputs: SLOTS[type][0].map((name) => ({ name, link: null })),
        outputs: SLOTS[type][1].map((name) => ({ name, links: [] })),
        findInputSlot(name) { return this.inputs.findIndex((i) => i.name === name); },
        connect(slot, target, to) {
            const input = typeof to === "number" ? to : target.findInputSlot(to);
            if (input < 0) return null;
            const link = { id: nextLink++, origin_id: this.id, origin_slot: slot, target_id: target.id, target_slot: input };
            links.set(link.id, link);
            this.outputs[slot].links.push(link.id);
            target.inputs[input].link = link.id;
            return link;
        },
    });
    const graph = {
        links, nodes: [],
        getNodeById(id) { return this.nodes.find((n) => n.id === id) ?? null; },
        add(node) { if (node.id == null || node.id === -1) node.id = 99; this.nodes.push(node); },
        remove(node) {
            for (const [id, link] of [...links]) {
                if (link.origin_id !== node.id && link.target_id !== node.id) continue;
                links.delete(id);
                const from = this.getNodeById(link.origin_id), to = this.getNodeById(link.target_id);
                if (from) from.outputs[link.origin_slot].links = from.outputs[link.origin_slot].links.filter((l) => l !== id);
                if (to) to.inputs[link.target_slot].link = null;
            }
            this.nodes = this.nodes.filter((n) => n !== node);
        },
    };
    const lite = {
        createNode: (type) => (type === "NotInstalled" ? null : { ...linked(-1, type), pos: [0, 0] }),
    };
    const [ckpt, lora, text, decode, save, copy, gone] = [
        linked(1, "CheckpointLoaderSimple"), linked(2, "LoraLoader"), linked(6, "CLIPTextEncode"),
        linked(8, "VAEDecode"), linked(9, "SaveImage", "Final"), linked(10, "SaveImage"), linked(11, "SaveImage"),
    ];
    for (const node of [ckpt, lora, text, decode, save, copy, gone]) graph.add(node);
    ckpt.connect(0, lora, "model");
    ckpt.connect(1, lora, "clip");
    lora.connect(1, text, "clip");
    ckpt.connect(2, decode, "vae");
    decode.connect(0, save, "images");
    decode.connect(0, copy, "images");
    decode.connect(0, gone, "images");
    save.mode = 4;
    const api = {
        1: { class_type: "PixlStashCheckpointLoader" },
        2: { class_type: "PixlStashAdapterLoader" },
        6: { class_type: "CLIPTextEncode" },
        8: { class_type: "VAEDecode" },
        9: { class_type: "PixlStashPictureSaver" },
        10: { class_type: "NotInstalled" },
        11: { class_type: "OtherSaver" },
        "75:3": { class_type: "PixlStashPictureSaver" },
    };
    const wires = () => [...links.values()]
        .map((l) => [l.origin_id, l.origin_slot, l.target_id, graph.getNodeById(l.target_id).inputs[l.target_slot].name])
        .sort();
    const before = wires();
    const swapped = swapNodes(graph, api, lite);
    const at = (id) => graph.getNodeById(id);
    results.swapped = {
        swapped, before, after: wires(),
        types: graph.nodes.map((n) => [n.id, n.type]).sort((a, b) => a[0] - b[0]),
        pos: [at(1).pos, at(2).pos, at(9).pos],
        // No narrower than it was laid out.
        width: at(2).size[0],
        titles: [at(9).title, at(2).title],
        mode: at(9).mode,
    };
}
{
    // A layout whose saver and LoRA loader are inside a subgraph (node 75):
    // each is replaced in the subgraph, wired to its inputs and outputs. As
    // ComfyUI 1.53 keeps a subgraph: ids are strings, an output's `links`
    // stays empty, and the saver's prefix is promoted onto node 75.
    const SLOTS = {
        LoraLoader: [["model", "clip"], ["MODEL", "CLIP"]],
        PixlStashAdapterLoader: [["model", "clip", "pixlstash_set"], ["MODEL", "CLIP", "STRING"]],
        SaveImage: [["images", "filename_prefix"], []],
        PixlStashPictureSaver: [["images", "filename_prefix", "pixlstash_set"], ["STRING"]],
    };
    const IN = "-10", OUT = "-20";
    const makeLinked = (graph, id, type) => ({
        id, type, mode: 0, pos: [id, 1], size: [200, 80], graph,
        inputs: SLOTS[type][0].map((name) => ({ name, link: null })),
        outputs: SLOTS[type][1].map((name) => ({ name, links: [] })),
        widgets: type === "PixlStashAdapterLoader" ? [{ name: "pixlstash_set", value: "" }]
            : type.includes("Save") ? [{ name: "filename_prefix", value: "old" }] : [],
        findInputSlot(name) { return this.inputs.findIndex((i) => i.name === name); },
    });
    const wire = (graph, from, slot, to, input) => {
        const link = { id: graph.nextLink++, origin_id: from, origin_slot: slot, target_id: to, target_slot: input };
        graph.links.set(link.id, link);
        return link;
    };
    const makeGraph = () => {
        const graph = {
            links: new Map(), nodes: [], nextLink: 1,
            getNodeById(id) { return this.nodes.find((n) => n.id === id) ?? null; },
            add(node) { node.graph = this; this.nodes.push(node); },
            remove(node) {
                for (const [id, link] of [...this.links]) {
                    if (link.origin_id === node.id || link.target_id === node.id) this.links.delete(id);
                }
                this.nodes = this.nodes.filter((n) => n !== node);
            },
        };
        // The subgraph's own inputs and outputs, as `SubgraphInput.connect`
        // and `SubgraphOutput.connect` wire them.
        graph.inputNode = { id: IN, slots: [0, 1, 2].map((at) => ({
            connect(input, node) { input.link = wire(graph, IN, at, node.id, node.inputs.indexOf(input)).id; },
        })) };
        graph.outputNode = { id: OUT, slots: [0, 1].map((at) => ({
            connect(output, node) { wire(graph, node.id, node.outputs.indexOf(output), OUT, at); },
        })) };
        return graph;
    };
    const connect = function (slot, target, to) {
        const input = typeof to === "number" ? to : target.findInputSlot(to);
        if (input < 0) return null;
        const link = wire(this.graph, this.id, slot, target.id, input);
        target.inputs[input].link = link.id;
        return link;
    };
    const root = makeGraph();
    const inner = makeGraph();
    const instance = {
        id: 75, type: "uuid-of-the-subgraph", title: "Upscale", subgraph: inner,
        inputs: [{ name: "model" }, { name: "images" }, { name: "filename_prefix", widget: { name: "filename_prefix" } }],
        widgets: [{ name: "filename_prefix", value: "upscaled" }],
    };
    root.add(instance);
    const lora = makeLinked(inner, "4", "LoraLoader");
    const save = makeLinked(inner, "3", "SaveImage");
    inner.add(lora);
    inner.add(save);
    inner.inputNode.slots[0].connect(lora.inputs[0], lora);
    inner.inputNode.slots[1].connect(save.inputs[0], save);
    inner.inputNode.slots[2].connect(save.inputs[1], save);
    inner.outputNode.slots[1].connect(lora.outputs[1], lora);
    const lite = { createNode: (type) => ({ ...makeLinked(null, -1, type), connect }) };
    const api = {
        "75:3": { class_type: "PixlStashPictureSaver", inputs: { filename_prefix: "PixlStash" } },
        "75:4": { class_type: "PixlStashAdapterLoader", inputs: { pixlstash_set: "Faces" } },
    };
    const swapped = swapNodes(root, api, lite);
    writeValues(root, api);
    results.swapped_inside = {
        swapped,
        root: root.nodes.map((n) => n.id),
        types: inner.nodes.map((n) => [n.id, n.type]).sort((a, b) => a[0] - b[0]),
        wires: [...inner.links.values()]
            .map((l) => [l.origin_id, l.origin_slot, l.target_id, l.target_slot]).sort(),
        // The prompt reads the promoted prefix, and the loader's own set.
        prefix: [instance.widgets[0].value, inner.getNodeById("3").widgets[0].value],
        set: inner.getNodeById("4").widgets.find((w) => w.name === "pixlstash_set")?.value,
    };
}
{
    // PixlStash's "Open original in ComfyUI": the workflow's own nodes.
    comfy();
    await saver.setup();
    results.original = await openLink(OTHER, { name: "Original", workflow: API }, "&pixlstash_original=1");
}
{
    // The original names files ComfyUI lacks that PixlStash's shelf holds.
    const { toasts } = comfy();
    await openLink(OTHER, { name: "Shelf", workflow: API, shelf_only: ["sdxl/a.safetensors", "b.pth"] },
        "&pixlstash_original=1");
    results.shelf_only = { toasts };
}
{
    // ComfyUI lists every file the graph names: nothing is said.
    const { toasts } = comfy();
    await openLink(OTHER, { name: "Listed", workflow: API, shelf_only: [] }, "&pixlstash_original=1");
    results.all_listed = { toasts };
}
{
    // Clone & edit: the canvas says what it is for, and the panel is told why.
    const told = [];
    linkEvents.addEventListener("guide", ({ detail }) => told.push(detail));
    const tag = () => app.rootGraph.extra[GUIDE_TAG] ?? null;
    comfy();
    await openLink(OTHER, { name: "Mine", workflow: API }, "&pixlstash_guide=inpaint&pixlstash_guide_why=" + "w".repeat(400));
    const guided = { tag: tag(), told: [...told], address: globalThis.window.location.href };
    // A kept layout that still carries the mark, opened by a plain link.
    comfy();
    await openLink(OTHER, { name: "Mine", workflow: API, editor: { nodes: [], extra: { [GUIDE_TAG]: "inpaint" } } });
    const plain = { tag: tag(), told: told.length };
    comfy();
    await openLink(OTHER, { name: "Mine", workflow: API }, "&pixlstash_guide=<b>");
    results.guided = { guided, plain, unknown: { tag: tag(), told: told.length } };
}
console.log(JSON.stringify(results));
"""


@unittest.skipUnless(shutil.which("node"), "needs node")
class RoundTripTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            js = pathlib.Path(tmp, "web", "js")
            js.mkdir(parents=True)
            pathlib.Path(tmp, "package.json").write_text('{"type": "module"}')
            pathlib.Path(tmp, "scripts").mkdir()
            pathlib.Path(tmp, "scripts", "app.js").write_text(
                "export const app = {\n"
                "    extensions: [],\n"
                "    registerExtension(extension) { this.extensions.push(extension); },\n"
                "};\n"
            )
            for name in (
                "convert_workflow.js",
                "link_badge.js",
                "open_run.js",
                "open_workflow.js",
                "save_workflow.js",
                "workflow_link.js",
            ):
                shutil.copy(ROOT / "web" / "js" / name, js)
            (js / "driver.js").write_text(DRIVER)
            done = subprocess.run(
                ["node", str(js / "driver.js"), json.dumps([AUTO, OTHER])],
                capture_output=True,
                text=True,
                timeout=60,
            )
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.results = json.loads(done.stdout.strip().splitlines()[-1])

    def test_a_link_for_the_original_asks_for_the_workflows_own_nodes(self):
        [(url, _method)] = self.results["original"]
        self.assertTrue(url.startswith("/pixlstash/workflow_graph?"))
        self.assertIn("waiting=true", url)
        self.assertNotIn("pixlstash_nodes", url)

    def test_an_original_names_the_models_only_the_shelf_holds(self):
        detail = self._one_toast("shelf_only", "warn", "2 models in this workflow")
        self.assertIn("a.safetensors, b.pth", detail)
        self.assertNotIn("sdxl/", detail)
        self.assertIn("adapted for PixlStash", detail)

    def test_an_original_comfyui_has_every_model_of_says_nothing(self):
        self.assertEqual(self.results["all_listed"]["toasts"], [])

    def test_a_clone_and_edit_link_marks_the_canvas_and_tells_the_panel(self):
        """Wrong if the mark or the reason stays on the address, if a reason of
        any length gets through, or if a plain link keeps an old mark."""
        got = self.results["guided"]
        self.assertEqual(got["guided"]["tag"], "inpaint")
        self.assertEqual(got["guided"]["told"], ["w" * 300])
        self.assertNotIn("pixlstash", got["guided"]["address"])
        self.assertEqual(got["plain"], {"tag": None, "told": 1})
        self.assertEqual(got["unknown"], {"tag": None, "told": 1})

    def _one_toast(self, scenario, severity, says):
        [(got, detail)] = self.results[scenario]["toasts"]
        self.assertEqual(got, severity)
        self.assertIn(says, detail)
        return detail

    # --- opening -------------------------------------------------------------

    def test_a_workflow_opens_as_a_saved_file_linked_to_it(self):
        opened = self.results["opened"]
        [(url, method)] = opened["sent"]
        self.assertEqual(method, "GET")
        self.assertTrue(url.startswith("/pixlstash/workflow_graph?"))
        # The waiting changes are in the graph, and every stage.
        self.assertIn("waiting=true", url)
        self.assertIn("all_stages=true", url)
        # And this pack's nodes in place of the stock ones.
        self.assertIn("pixlstash_nodes=true", url)
        # Under the file's own name, in `pixlstash/`: no name is asked for.
        path = "workflows/pixlstash/Portrait v2.json"
        self.assertEqual(opened["loads"], [["api", "pixlstash/Portrait v2"]])
        # What reached the file: linked to the workflow, an automatic one as
        # much as a manual one, and to this file and no other.
        self.assertEqual(
            opened["saved"],
            [[path, {"pixlstash_workflow_id": AUTO, "pixlstash_file": path}]],
        )
        self.assertEqual(
            opened["opening"], {"version": 3, "waiting": True, "opening": True}
        )
        self.assertEqual(opened["toasts"], [])

    def test_making_the_file_is_not_a_save_back_to_pixlstash(self):
        """The save hook is listening, and only the graph was fetched."""
        self.assertEqual(len(self.results["opened"]["sent"]), 1)

    def test_the_loader_for_people_goes_after_the_model_source(self):
        opened = self.results["opened"]
        self.assertEqual(opened["show"], "People who fit")
        self.assertEqual(
            opened["wires"],
            [
                [1, 0, 99, "model"],
                [1, 1, 99, "clip"],
                [99, 0, 3, "model"],
                [99, 1, 6, "clip"],
            ],
        )
        # Arranged again, since ComfyUI arranged before the loader was on.
        self.assertEqual(opened["arranged"], 1)

    def test_a_draft_opens_as_its_template_linked_to_its_workflow(self):
        """PixlStash #2000. Wrong if the API loader is asked for a graph there
        is none of, if a loader for people is put on a template, or if the file
        is not linked: its save is what gives the draft its graph."""
        draft = self.results["draft"]
        [(url, _method)] = draft["sent"]
        self.assertIn("drafts=true", url)
        self.assertEqual(draft["loads"], [["editor", "pixlstash/Template"]])
        path = "workflows/pixlstash/Template.json"
        self.assertEqual(
            draft["saved"],
            [[path, {"pixlstash_workflow_id": OTHER, "pixlstash_file": path}]],
        )
        self.assertEqual(draft["version"], 1)
        self.assertEqual((draft["loaders"], draft["wires"]), (0, []))
        self._one_toast("draft", "info", "draft from a ComfyUI template")

    def test_a_draft_with_nothing_to_open_is_said(self):
        result = self.results["draft_without_editor"]
        self.assertEqual(result["loads"], [])
        self._one_toast("draft_without_editor", "error", "It is a draft.")

    def test_a_layout_opens_with_the_values_of_now(self):
        laid = self.results["laid_out"]
        self.assertEqual(laid["loads"], [["editor", "pixlstash/Laid out"]])
        self.assertEqual((laid["steps"], laid["text"]), (25, "new words"))
        # The layout is left as the reader arranged it.
        self.assertEqual(laid["arranged"], 0)
        self.assertEqual(laid["toasts"], [])
        self.assertEqual(laid["saved"], ["workflows/pixlstash/Laid out.json"])

    def test_a_layouts_own_loader_is_kept_and_no_other_put_on(self):
        laid = self.results["laid_out"]
        self.assertEqual((laid["loaders"], laid["wires"]), (1, []))

    def test_a_layout_that_is_not_the_graph_is_not_used(self):
        """PixlStash stores a layout on the word of whoever saved it. What
        binds it to the graph is this: it is converted on the canvas and used
        only when it comes out as the graph PixlStash sent."""
        for name in ("another_graph", "somebody_picked", "throws", "value_not_written"):
            with self.subTest(name=name):
                result = self.results[f"layout_{name}"]
                self.assertEqual(
                    result["loads"],
                    [["editor", "pixlstash/Not it"], ["api", "pixlstash/Not it"]],
                )
                # The graph itself is what is on the canvas.
                self.assertEqual(result["nodes"], [1, 3, 6])
                self.assertEqual(result["toasts"], [])

    def test_a_layouts_stock_node_becomes_the_packs_where_it_stands(self):
        """A layout holds the nodes it was saved with; PixlStash may since
        open the workflow with one of this pack's in a stock node's place.
        The node is replaced under its id, where it was, wired as it was."""
        result = self.results["swapped"]
        self.assertEqual(result["swapped"], ["1", "2", "9", "11"])
        self.assertEqual(
            result["types"],
            [
                [1, "PixlStashCheckpointLoader"],
                [2, "PixlStashAdapterLoader"],
                [6, "CLIPTextEncode"],
                [8, "VAEDecode"],
                [9, "PixlStashPictureSaver"],
                # A class this ComfyUI does not have: the node is left, and
                # the canvas then converts to another graph, which costs the
                # layout and nothing else.
                [10, "SaveImage"],
                [11, "OtherSaver"],
            ],
        )
        # Every wire is where it was, but the one the new node has no input
        # for: that is a canvas the caller's check does not take for the graph.
        lost = [8, 0, 11, "images"]
        self.assertIn(lost, result["before"])
        self.assertEqual(
            result["after"], [wire for wire in result["before"] if wire != lost]
        )
        self.assertEqual(result["pos"], [[10, 7], [20, 7], [90, 7]])
        self.assertEqual(result["width"], 320)
        # A name the owner gave stays; the stock node's own name does not.
        self.assertEqual(result["titles"], ["Final", "Load PixlStashAdapterLoader"])
        # Bypassed stays bypassed.
        self.assertEqual(result["mode"], 4)

    def test_a_node_inside_a_subgraph_is_replaced_in_it(self):
        """A layout's subgraph stays one: the stock node inside it becomes
        the pack's where it stands, wired to the subgraph's own inputs and
        outputs, and takes the graph's values. A layout dropped over it opens
        the graph ComfyUI's API loader lays out, with no subgraph at all."""
        result = self.results["swapped_inside"]
        self.assertEqual(result["swapped"], ["75:3", "75:4"])
        self.assertEqual(result["root"], [75])
        self.assertEqual(
            result["types"],
            [["3", "PixlStashPictureSaver"], ["4", "PixlStashAdapterLoader"]],
        )
        # The subgraph's input 0 into the loader's model, 1 and 2 into the
        # saver's images and prefix, and the loader's CLIP out as its output 1.
        self.assertEqual(
            result["wires"],
            [
                ["-10", 0, "4", 0],
                ["-10", 1, "3", 0],
                ["-10", 2, "3", 1],
                ["4", 1, "-20", 1],
            ],
        )
        # A promoted value goes on the subgraph's node, where a prompt reads it.
        self.assertEqual(result["prefix"], ["PixlStash", "old"])
        self.assertEqual(result["set"], "Faces")

    def test_what_makes_a_canvas_another_graph(self):
        differs = self.results["differs"]
        self.assertIsNone(differs["same"])
        self.assertIsNone(differs["float_noise"])
        self.assertIsNone(differs["canvas_only_value"])
        self.assertIsNone(differs["same_seed"])
        for name in ("rewired", "extra_link", "another_class", "near_seed"):
            with self.subTest(name=name):
                self.assertIsInstance(differs[name], str)

    def test_the_owners_bypassed_loader_is_left_as_it_is(self):
        result = self.results["bypassed_loader"]
        self.assertEqual(result["loads"], [["editor", "pixlstash/Bypassed"]])
        self.assertEqual(result["kept"], "e" * 64)
        # It is not the loader for people: that one is put on beside it.
        self.assertEqual((result["loaders"], result["wires"]), (2, 4))

    def test_a_graph_the_loader_cannot_go_on_says_why(self):
        result = self.results["unplaceable"]
        self._one_toast("unplaceable", "warn", "It loads two models.")
        self.assertEqual((result["wires"], result["nodes"]), ([], 3))

    def test_the_loader_goes_on_a_graph_out_of_a_subgraph(self):
        self.assertEqual(
            self.results["renamed"],
            {
                "toasts": [],
                "placed": True,
                "wires": [["75_70", 0, 99, "model"], [99, 0, "75_63", "model"]],
            },
        )

    def test_a_model_loaded_twice_gets_a_loader_after_each_copy(self):
        self.assertEqual(
            self.results["copies"],
            {
                "toasts": [],
                "placed": 99,
                "wires": [
                    [1, 0, 99, "model"],
                    [2, 0, 99, "clip"],
                    [99, 0, 3, "model"],
                    [99, 1, 4, "clip"],
                    [11, 0, 100, "model"],
                    [100, 0, 13, "model"],
                ],
                "shows": ["People who fit", "People who fit"],
            },
        )

    def test_the_loader_goes_inside_the_subgraph_the_model_is_loaded_in(self):
        """Wrong if the loader is refused, lands on the root canvas, or leaves
        a reader of either source reading it past the loader."""
        result = self.results["inside_subgraph"]
        self.assertEqual(
            (result["toasts"], result["placed"], result["root"], result["loaders"]),
            ([], "99", 3, 1),
        )
        self.assertEqual(
            result["inner"],
            sorted(
                [
                    ["12", 0, "99", 0],
                    ["10", 0, "99", 1],
                    ["99", 0, "20", 0],
                    ["20", 0, "-20", 0],
                    ["99", 1, "-20", 1],
                    ["10", 0, "77", 0],
                ]
            ),
        )

    def test_a_kept_loader_is_found_in_a_nested_subgraph(self):
        """Wrong if a loader the graph holds as "1:75:4" counts as a kept one,
        or one it does not hold is missed, which puts a second loader on."""
        self.assertEqual(
            self.results["kept_nested"], {"kept": 4, "own": None, "rootKey": 4}
        )

    def test_a_copy_that_cannot_be_rewired_leaves_the_canvas_alone(self):
        result = self.results["copy_lost"]
        self._one_toast(
            "copy_lost", "warn", "does not hold every node that reads its model"
        )
        self.assertEqual(
            (result["placed"], result["wires"], result["nodes"]), (None, [], 6)
        )

    def test_no_place_from_pixlstash_puts_no_loader_on(self):
        self.assertEqual(self.results["no_place"], 2)

    def test_a_base_model_and_its_refiner_get_a_loader_each(self):
        self.assertEqual(
            self.results["base_and_refiner"],
            {
                "toasts": [],
                "placed": 99,
                "wires": [
                    [4, 0, 99, "model"],
                    [4, 1, 99, "clip"],
                    [99, 0, 7, "model"],
                    [99, 1, 6, "clip"],
                    [12, 0, 100, "model"],
                    [12, 1, 100, "clip"],
                    [100, 0, 15, "model"],
                    [100, 1, 16, "clip"],
                ],
                "loaders": 2,
            },
        )

    def test_a_load_whose_promise_was_dropped_is_waited_for(self):
        """Not placed on, and not saved from, a canvas the graph is not on yet."""
        self.assertEqual(
            self.results["dropped_promise"],
            {"toasts": [], "wires": 4, "saved": ["workflows/pixlstash/Late.json"]},
        )

    def test_no_loader_where_nobody_has_a_lora(self):
        self.assertEqual(self.results["nobody"], {"toasts": [], "nodes": 3})

    def test_a_graph_rebuilt_from_a_recipe_is_warned_about(self):
        """No seed, and models PixlStash forgot: said before the first queue,
        or it fails with no explanation."""
        self._one_toast(
            "rebuilt",
            "warn",
            "Rebuilt from a saved recipe: set a seed and pick 3 model(s) "
            "PixlStash no longer knows before you queue it.",
        )

    def test_another_workflows_file_of_the_same_name_is_left_alone(self):
        same = self.results["same_name"]
        self.assertNotIn(
            "workflows/pixlstash/Same.json", [path for path, _ in same["saved"]]
        )
        self.assertEqual(same["loads"][0], ["api", "pixlstash/Same (2) (opening)"])

    def test_the_workflows_own_file_is_opened_over_in_its_own_tab(self):
        """Built beside it, loaded into the file's tab, and that tab saved:
        the one way ComfyUI replaces a file whatever state its tab is in."""
        same = self.results["same_name"]
        mine = "workflows/pixlstash/Same (2).json"
        self.assertEqual(same["loads"][1], ["editor", f"into {mine}"])
        self.assertEqual(
            same["closed"], ["workflows/pixlstash/Same (2) (opening).json"]
        )
        self.assertEqual(
            same["saved"],
            [[mine, {"pixlstash_workflow_id": AUTO, "pixlstash_file": mine}]],
        )
        self.assertEqual(same["version"], 2)
        # Only the graph was fetched: this save is not one to send back.
        self.assertEqual(same["sent"], 1)

    def test_the_folder_is_read_again_before_a_file_is_taken_for_missing(self):
        """Found as this workflow's own file, so it is loaded into, not
        saved beside under a name ComfyUI would refuse."""
        late = self.results["unlisted_file"]
        mine = "workflows/pixlstash/Late.json"
        self.assertEqual(late["loads"][0], ["api", "pixlstash/Late (opening)"])
        self.assertEqual(late["loads"][1], ["editor", f"into {mine}"])
        self.assertEqual(late["saved"], [mine])

    def test_a_save_pixlstash_never_received_is_not_opened_over(self):
        """The workflow still opens, as a file beside the unsent one."""
        result = self.results["unsent_file"]
        self._one_toast("unsent_file", "warn", "Unsent is also open elsewhere.")
        self.assertEqual(result["loads"], [["api", "pixlstash/Unsent (2)"]])
        self.assertEqual(result["saved"], ["workflows/pixlstash/Unsent (2).json"])
        self.assertEqual(result["closed"], [])

    def test_unsaved_changes_are_not_opened_over(self):
        """The workflow still opens, as a file beside the unsaved tab."""
        result = self.results["unsaved_tab"]
        self._one_toast("unsaved_tab", "warn", "Busy is also open elsewhere.")
        self.assertEqual(result["loads"], [["api", "pixlstash/Busy (2)"]])
        self.assertEqual(result["saved"], ["workflows/pixlstash/Busy (2).json"])
        self.assertEqual(result["closed"], [])

    def test_the_copy_beside_unsaved_changes_is_opened_over_next_time(self):
        result = self.results["unsaved_tab_again"]
        beside = "workflows/pixlstash/Busy (2).json"
        self._one_toast("unsaved_tab_again", "warn", "Busy is also open elsewhere.")
        self.assertEqual(result["loads"][1], ["editor", f"into {beside}"])
        self.assertEqual(result["saved"], [beside])

    def test_saving_the_old_copy_after_the_new_one_says_it_replaced_a_newer(self):
        """Each copy sends the version it was read at, the old one from the
        browser's storage, as a page opened later would."""
        result = self.results["old_copy_saved_last"]
        self.assertEqual(result["beside"], "workflows/pixlstash/Twice (2).json")
        self.assertEqual(result["read"], [3, 3])
        self.assertEqual(
            result["stored"],
            {
                "PixlStash.read:workflows/pixlstash/Twice.json": "5",
                "PixlStash.read:workflows/pixlstash/Twice (2).json": "4",
            },
        )
        severities = [severity for severity, _ in result["toasts"]]
        self.assertEqual(severities, ["warn", "success", "warn"])
        self.assertIn("also open elsewhere", result["toasts"][0][1])
        self.assertIn(
            "A newer version in PixlStash was replaced", result["toasts"][2][1]
        )

    def test_a_store_that_cannot_save_the_file_leaves_an_unsaved_tab(self):
        result = self.results["no_file"]
        self._one_toast("no_file", "info", "Save to PixlStash")
        self.assertEqual((result["loads"], result["saved"]), ([["api", "Old"]], []))
        # No file, so no file to send saves from.
        self.assertIsNone(result["file"])

    def test_a_tab_that_could_not_be_made_the_file_is_left_untagged(self):
        """The file's path is written only once the tab is that file, so a
        failed load does not leave it pointing at a file never written."""
        result = self.results["load_refused"]
        self._one_toast("load_refused", "info", "Save to PixlStash")
        self.assertEqual(result["saved"], [])
        self.assertIsNone(result["file"])

    def test_the_tab_name_is_sanitised_with_no_store_to_save_a_file(self):
        self.assertEqual(self.results["no_file_name"]["loads"], [["api", "a b c"]])

    def test_a_name_becomes_a_file_name(self):
        self.assertEqual(
            self.results["stems"],
            [
                "a b c", "PixlStash workflow", "Fine name",
                "CON workflow", "nul workflow", "LPT1 workflow", "console",
            ],
        )  # fmt: skip

    # --- saving --------------------------------------------------------------

    def test_a_save_sends_both_documents_to_the_workflow_it_was_opened_from(self):
        first, second = self.results["saved"]["sent"]
        self.assertEqual(first["url"], "/pixlstash/workflows/save")
        self.assertEqual(first["method"], "POST")
        self.assertEqual(first["auth"], "Bearer example-token")
        self.assertEqual(
            first["body"],
            {
                "workflow_key": AUTO,
                "workflow": {"nodes": [{"id": 1, "type": "x"}]},
                "output": {"1": {}},
                "read_version": 3,
                "waiting_applied": True,
                "opening": "c" * 32,
            },
        )
        # The next save was read at the version this one made, what waited is
        # no longer waiting, and it is of the same opening.
        self.assertEqual(
            (
                second["body"]["read_version"],
                second["body"]["waiting_applied"],
                second["body"]["opening"],
            ),
            (4, False, "c" * 32),
        )
        self.assertEqual(
            self.results["saved"]["toasts"][0],
            ["success", "Saved to PixlStash: Portrait, version 4."],
        )
        self.assertFalse(self.results["saved"]["unsent"])

    def test_a_changed_checkpoint_links_the_canvas_to_the_new_workflow(self):
        result = self.results["new_workflow"]
        self._one_toast(
            "new_workflow",
            "success",
            "Saved to PixlStash as a new workflow, Portrait (new checkpoint): "
            "the checkpoint changed.",
        )
        self.assertEqual(result["tag"], OTHER)
        # The file is saved again with the new link, and that is not sent.
        self.assertEqual(result["saved"], ["workflows/pixlstash/Portrait.json"])
        self.assertEqual(len(result["sent"]), 1)
        # PixlStash names the new workflow: no name is sent for it.
        self.assertNotIn("name", result["sent"][0]["body"])

    def test_a_run_opens_as_a_file_of_its_own_marked_to_save_as_new(self):
        """The Run popup's Open in ComfyUI. Wrong if the workflow's own file
        is opened over, or the file is not marked: its saves would then go
        over the workflow."""
        opened = self.results["run_opened"]
        [(url, method)] = opened["sent"]
        self.assertEqual(method, "GET")
        self.assertTrue(url.startswith("/pixlstash/workflow_graph?"))
        self.assertIn(f"run={'d' * 32}", url)
        self.assertIn("workflow_key=auto%3A", url)
        # PixlStash holds the run's graph whole: nothing else is asked of it.
        for other in ("waiting", "all_stages", "pixlstash_nodes", "drafts"):
            self.assertNotIn(other, url)
        # Off the address, so a reload does not open it again.
        self.assertEqual(opened["address"], "http://comfy.test/")
        path = "workflows/pixlstash/Portrait (2).json"
        self.assertEqual(opened["loads"], [["api", "pixlstash/Portrait (2)"]])
        self.assertEqual(
            opened["saved"],
            [
                [
                    path,
                    {
                        "pixlstash_workflow_id": AUTO,
                        "pixlstash_save_as_new": True,
                        "pixlstash_file": path,
                    },
                ]
            ],
        )
        self.assertEqual(opened["closed"], [])
        self._one_toast("run_opened", "info", "saves a new workflow to PixlStash")

    def test_a_runs_file_is_not_the_file_of_the_workflow_it_came_from(self):
        result = self.results["run_file_is_nobodys"]
        self.assertEqual(result["loads"], [["api", "pixlstash/Kept (2)"]])
        self.assertEqual(result["toasts"], [])

    def test_a_layout_kept_from_a_run_does_not_make_its_workflow_a_run(self):
        """Wrong if the mark reaches the file: every save of that workflow
        would then make another new one."""
        result = self.results["layout_from_a_run"]
        self.assertEqual(result["loads"], [["editor", "pixlstash/Was a run"]])
        path = "workflows/pixlstash/Was a run.json"
        self.assertEqual(
            result["saved"],
            [[path, {"ds": 1, "pixlstash_workflow_id": AUTO, "pixlstash_file": path}]],
        )

    def test_a_link_that_names_no_run_asks_for_nothing(self):
        result = self.results["not_a_run"]
        self._one_toast("not_a_run", "error", "not a link from PixlStash's Run popup")
        self.assertEqual((result["sent"], result["loads"]), ([], []))

    def test_a_run_is_saved_as_a_new_workflow_and_then_as_versions_of_it(self):
        result = self.results["run_saved"]
        first, second = result["sent"]
        # Named for the workflow it came from, on the route that stores a new
        # one. The route says so and the body does not: a body flag is what
        # an older proxy would drop, saving over the workflow.
        self.assertEqual(first["body"]["workflow_key"], AUTO)
        self.assertEqual(first["url"], "/pixlstash/workflows/save_new")
        self.assertNotIn("as_new", first["body"])
        # From then on the canvas is the new workflow's, and saves over it.
        self.assertEqual((result["tag"], result["marked"]), (OTHER, False))
        self.assertEqual(second["body"]["workflow_key"], OTHER)
        self.assertEqual(second["url"], "/pixlstash/workflows/save")
        self.assertEqual(
            result["toasts"][0],
            [
                "success",
                "Saved to PixlStash as a new workflow, Portrait (from a run).",
            ],
        )
        # The document is kept as the new workflow's layout: not marked, or
        # that workflow would open as a run again.
        self.assertEqual(
            first["body"]["workflow"]["extra"],
            {
                "pixlstash_workflow_id": AUTO,
                "pixlstash_file": "workflows/pixlstash/Portrait.json",
                "ds": 1,
            },
        )
        # An ordinary save never goes there.
        for sent in self.results["saved"]["sent"]:
            self.assertEqual(sent["url"], "/pixlstash/workflows/save")

    def test_a_run_saved_behind_another_canvas_stays_a_new_workflow(self):
        """Never linked to the workflow it came from by a save that missed."""
        result = self.results["run_saved_after_a_switch"]
        self.assertEqual((result["tag"], result["marked"]), (AUTO, True))
        self.assertNotIn("checkpoint", result["toasts"][0][1])
        self.assertIn("another new workflow", result["toasts"][0][1])

    def test_a_comfyui_not_restarted_since_the_update_stores_nothing(self):
        """It has this script and not the route. Wrong if the save falls back
        to the ordinary route: that is the run saved over its workflow."""
        result = self.results["run_saved_before_a_restart"]
        self.assertEqual(
            [sent["url"] for sent in result["sent"]], ["/pixlstash/workflows/save_new"]
        )
        self._one_toast("run_saved_before_a_restart", "error", "has to be restarted")
        self.assertEqual((result["tag"], result["marked"]), (AUTO, True))
        self.assertTrue(result["unsent"])
        # A workflow PixlStash no longer has is said as it always was.
        self._one_toast(
            "run_of_a_workflow_that_is_gone", "warn", "is not a workflow in this"
        )

    def test_another_canvas_is_never_linked_to_the_new_workflow(self):
        """The reader switched tabs while the save was on its way."""
        result = self.results["new_workflow_after_a_switch"]
        self._one_toast("new_workflow_after_a_switch", "warn", "still linked")
        self.assertEqual((result["tag"], result["saved"]), (AUTO, []))

    def test_a_replaced_newer_version_is_said(self):
        detail = self._one_toast("replaced_newer", "warn", "version 6")
        self.assertIn("newer version in PixlStash was replaced", detail)

    def test_an_unreachable_pixlstash_is_said_once_and_remembered(self):
        """Two saves, one toast: an autosave must not repeat it. And the file
        is noted as holding a save PixlStash never received."""
        detail = self._one_toast("offline", "error", "cannot be reached")
        self.assertIn("the next save tries again", detail)
        self.assertTrue(self.results["offline"]["unsent"])

    def test_a_by_hand_failure_is_not_a_comfyui_save_left_unsent(self):
        """The menu command saves nothing to ComfyUI, so a failure must not
        mark the file, or opening it later is refused for nothing."""
        detail = self._one_toast("offline_by_hand", "error", "cannot be reached")
        self.assertIn("try again", detail)
        self.assertNotIn("It is saved in ComfyUI", detail)
        self.assertFalse(self.results["offline_by_hand"]["unsent"])

    def test_a_node_that_will_not_convert_is_said(self):
        self._one_toast("will_not_convert", "error", "no node Foo")
        self.assertEqual(self.results["will_not_convert"]["sent"], [])

    def test_a_workflow_pixlstash_does_not_have_offers_export(self):
        self._one_toast("unknown_workflow", "warn", "Save as new workflow in PixlStash")

    def test_what_pixlstash_refused_reaches_the_toast(self):
        self._one_toast("refused", "error", "Too large")

    def test_picking_people_is_nothing_new_to_save(self):
        """Said once for two saves: autosave must not repeat it."""
        self.assertEqual(
            self.results["people_only"]["toasts"],
            [["info", "Nothing new to save. The people picked here stay in ComfyUI."]],
        )

    def test_a_save_of_nothing_new_is_quiet_unless_asked_for(self):
        self.assertEqual(self.results["unchanged"]["toasts"], [])
        self._one_toast("unchanged_by_hand", "info", "Nothing new to save")

    def test_a_persons_lora_in_an_ordinary_loader_is_named_once(self):
        """Two saves: each is said, the sentence about the LoRA once."""
        toasts = self.results["persons_lora"]["toasts"]
        self.assertEqual(
            [detail for severity, detail in toasts if severity == "warn"],
            [
                "Anna v2 is Anna's and is not saved with the workflow. "
                "Pick people in the PixlStash loader beside the model."
            ],
        )
        self.assertEqual(len(toasts), 3)

    def test_a_canvas_that_is_not_linked_sends_nothing(self):
        self.assertEqual(
            (self.results["not_linked"]["sent"], self.results["not_linked"]["toasts"]),
            ([], []),
        )
        self._one_toast(
            "not_linked_by_hand", "warn", "Save as new workflow in PixlStash"
        )
        self.assertEqual(self.results["not_linked_by_hand"]["sent"], [])

    def test_only_the_file_pixlstash_opened_saves_back(self):
        """The id alone is in every picture the canvas made and every
        duplicate of its tab. Saving one of those sends nothing, and says so
        once; the menu command is the reader saying they mean it."""
        for scenario in ("not_the_file", "no_file_tag"):
            with self.subTest(scenario=scenario):
                self.assertEqual(self.results[scenario]["sent"], [])
                self._one_toast(scenario, "info", "not the file PixlStash opened")
        by_hand = self.results["not_the_file_by_hand"]
        self.assertEqual(len(by_hand["sent"]), 1)
        self.assertEqual(by_hand["sent"][0]["body"]["workflow_key"], AUTO)

    def test_a_file_saved_behind_another_tab_is_said_not_dropped(self):
        self._one_toast("another_tab", "warn", "saved while another workflow")
        self.assertEqual(self.results["another_tab"]["sent"], [])
        # It is not the file PixlStash opened, so no save of it is owed.
        self.assertEqual(self.results["another_tab"]["stored"], [])

    def test_a_save_that_was_not_sent_is_remembered_however_it_was_missed(self):
        """ComfyUI wrote the opened file and PixlStash never got it: behind
        another tab, or the tab switched mid-send. Opening the workflow from
        PixlStash again must not write over that file, as when a send fails."""
        behind = self.results["opened_file_behind_another_tab"]
        self._one_toast(
            "opened_file_behind_another_tab", "warn", "saved while another workflow"
        )
        self.assertEqual(
            behind["stored"], ["PixlStash.unsent:workflows/pixlstash/Behind.json"]
        )
        switched = self.results["switched_while_converting"]
        self._one_toast("switched_while_converting", "warn", "You switched workflows")
        self.assertEqual(switched["sent"], [])
        self.assertTrue(switched["unsent"])

    # --- the hook ------------------------------------------------------------

    def test_comfyuis_save_is_what_sends(self):
        hook = self.results["hook"]
        self.assertEqual((hook["afterSave"], hook["afterQuiet"]), (1, 1))
        # Quiet is per file: the pack saving another does not drop this one.
        self.assertEqual(hook["afterOthersQuiet"], 2)

    def test_a_copy_made_with_save_as_is_unlinked(self):
        hook = self.results["hook"]
        self.assertEqual(hook["copy"], {"extra": {"ds": 1}})
        self.assertTrue(hook["same"])
        self.assertIn(
            ["info", "Saved as a copy that is not linked to PixlStash."],
            [
                [severity, detail.split(" Pick ")[0]]
                for severity, detail in hook["toasts"]
            ],
        )

    def test_a_comfyui_without_the_hook_says_so_once_and_offers_the_command(self):
        """Loaded twice, said once: not on every page load."""
        result = self.results["no_hook"]
        self._one_toast("no_hook", "warn", "Save to PixlStash")
        self.assertEqual(
            result["commands"],
            ["Save to PixlStash", "Save as new workflow in PixlStash"],
        )
        self.assertEqual(
            result["menu"],
            [
                {
                    "path": ["PixlStash"],
                    "commands": ["PixlStash.SaveWorkflow", "PixlStash.ConvertWorkflow"],
                }
            ],
        )

    # --- what the canvas shows of its link -----------------------------------

    def test_save_to_pixlstash_is_greyed_out_where_there_is_no_link(self):
        """Greyed where the canvas carries no workflow's id. A copy carries
        one and the command saves it over that workflow, so it stays on."""
        link = self.results["link"]
        self.assertEqual(
            {name: link[name] for name in ("none", "linked", "copy", "no_file_tag")},
            {
                "none": {"state": None, "greyed": True},
                "linked": {"state": "linked", "greyed": False},
                "copy": {"state": "copy", "greyed": False},
                "no_file_tag": {"state": "copy", "greyed": False},
            },
        )
        self.assertTrue(link["other_item_untouched"])

    def test_a_run_is_not_called_linked_to_the_workflow_it_came_from(self):
        """The sign says a save is the workflow's next version, which is the
        one thing a run's save is not. *Save to PixlStash* stays on: by hand
        it sends the run as a new workflow too."""
        self.assertEqual(self.results["link"]["run"], {"state": "new", "greyed": False})
        self.assertEqual(self.results["sign"]["a_run"], "none")

    def test_the_sign_shows_only_on_the_file_pixlstash_opened(self):
        self.assertEqual(
            self.results["sign"],
            {
                "not_linked": "never made",
                "linked": "flex",
                "says": ["Linked to PixlStash"],
                "in_the_canvas_panel": True,
                "at_the_foot": True,
                "a_copy": "none",
                "a_run": "none",
                "after_a_store_action": "flex",
                "after_a_graph_load": "none",
                "put_back": True,
            },
        )


if __name__ == "__main__":
    unittest.main()
