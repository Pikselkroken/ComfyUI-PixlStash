/**
 * The PixlStash guide beside the graph.
 *
 * PixlStash's *Clone & edit* opens a copy of a workflow to be changed for one
 * of its operations (Inpaint, Outpaint, ...). This shows that operation's
 * steps in ComfyUI's sidebar, ticked as the canvas gets them, marks the node
 * the next step is about, and says once, in a box that stays until it is
 * closed, what the reader is looking at and where the whole guide is.
 *
 * The steps are PixlStash's: the canvas goes to it as ComfyUI would submit it
 * (`/pixlstash/operation_steps`) and it answers what is still missing, by the
 * rule its own operation pages go by. Only the last one, *Save it*, is known
 * here.
 *
 * Which operation a canvas is for is in the graph (`GUIDE_TAG`), so the panel
 * follows the tab that is showing and outlives a reload. A canvas with none
 * has no guide, and where there never was one the sidebar gets no button.
 *
 * The sidebar tab is ComfyUI's extension interface; `graphChanged` is its own
 * event for every edit (checked against frontend 1.61.16).
 */

import { api } from "../../scripts/api.js";
import { app } from "../../scripts/app.js";
import { el } from "./modal_dom.js";
import { GUIDE_TAG, OPERATIONS, TOKEN_FIX, apiToken, linkEvents, openings, rootGraph } from "./workflow_link.js";

const TAB = "pixlstash-guide";
const CHECK_DELAY_MS = 400;
const AMBER = "#c47a1e";
const GREEN = "#2a7d3e";
const LOGO = new URL("./img/Logo.png", import.meta.url).href;

// What PixlStash last answered for the canvas showing: `{ label, title, steps,
// guide_path }`, or `{ error }`. Null before the first answer.
let guide = null;
let host = null;       // the sidebar tab's element while it is open
let box = null;        // the message over the canvas
let registered = false;
let asked = 0;
let timer = null;

/** The operation the canvas showing is being changed for, or null. */
function operationOf() {
    const operation = rootGraph()?.extra?.[GUIDE_TAG];
    return OPERATIONS.includes(operation) ? operation : null;
}

/** Whether PixlStash has this canvas as it stands. */
function isSaved() {
    const active = app.extensionManager?.workflow?.activeWorkflow;
    return !!active && !active.isModified && !!openings.get(active.path)?.saved;
}

/** The steps, the last one as ComfyUI knows it. */
const stepsOf = () => (guide?.steps ?? []).map((step) => (step.id === "save" ? { ...step, done: isSaved() } : step));

/** The index of the step to do now: the first one not done, or -1. */
export const currentStep = (steps) => steps.findIndex((step) => !step.done);

/**
 * The guide's page on the PixlStash this ComfyUI is linked to, or null: where
 * PixlStash says it has no address to link to (`guide_path` is null), and
 * where the one in the settings is not a web address.
 */
export function guideUrl(path, server = app.ui.settings.getSettingValue("PixlStash.ServerURL", "")) {
    if (typeof path !== "string" || !path.startsWith("/guide/")) return null;
    try {
        const base = new URL(String(server ?? "").trim());
        if (!["http:", "https:"].includes(base.protocol)) return null;
        return base.origin + base.pathname.replace(/\/+$/, "") + path;
    } catch {
        return null;
    }
}

const icon = (name, size = 12) => el("i", { className: `pi pi-${name}`, style: `font-size:${size}px` });

function guideLink(words) {
    const url = guideUrl(guide?.guide_path);
    if (!url) return null;
    const link = el("a", {
        href: url, target: "_blank", rel: "noopener noreferrer",
        style: "display:inline-flex;align-items:center;gap:6px;color:var(--input-text);font-weight:600;text-underline-offset:3px;",
    });
    link.append(words, icon("external-link"));
    return link;
}

function closeButton(onclick) {
    const button = el("button", {
        type: "button", onclick,
        style: "margin-left:auto;display:grid;place-items:center;width:24px;height:24px;padding:0;border:0;" +
            "border-radius:4px;background:none;color:var(--descrip-text);cursor:pointer;",
    });
    button.setAttribute("aria-label", "Close");
    button.append(icon("times"));
    return button;
}

// --- the node the step is about ----------------------------------------------

/**
 * Node `id` ("12", or "12:3" inside a subgraph) as it shows on `shown`: the
 * node itself, or the subgraph it is in where that is what is on the canvas.
 */
export function shownNode(id, shown, root = rootGraph()) {
    let graph = root, found = null;
    for (const part of String(id ?? "").split(":")) {
        const node = graph?.getNodeById?.(part) ?? graph?.getNodeById?.(Number(part)) ?? null;
        if (!node) return found;
        if (graph === shown) found = node;
        graph = node.subgraph;
    }
    return found;
}

function markedStep() {
    if (!host || !operationOf()) return null;
    const steps = stepsOf();
    const at = currentStep(steps);
    const node = steps[at]?.node_id ? shownNode(steps[at].node_id, app.canvas?.graph) : null;
    return node ? { node, words: `Step ${at + 1}: ${steps[at].hint}` } : null;
}

function drawMark(ctx) {
    const { node, words } = markedStep() ?? {};
    if (!node) return;
    const [x, y, width, height] = node.boundingRect ?? node.getBounding();
    ctx.save();
    ctx.strokeStyle = ctx.fillStyle = AMBER;
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.roundRect(x - 5, y - 5, width + 10, height + 10, 10);
    ctx.stroke();
    ctx.font = "600 13px sans-serif";
    ctx.textBaseline = "middle";
    ctx.beginPath();
    ctx.roundRect(x - 6, y - 34, ctx.measureText(words).width + 16, 22, 4);
    ctx.fill();
    ctx.fillStyle = "#fff";
    ctx.fillText(words, x + 2, y - 23);
    ctx.restore();
}

/** Draw the mark after whatever the canvas draws in front of its nodes. */
function hookCanvas() {
    const canvas = app.canvas;
    if (!canvas || canvas.pixlstashMark) return;
    const before = canvas.onDrawForeground;
    canvas.onDrawForeground = function (ctx, ...rest) {
        before?.call(this, ctx, ...rest);
        drawMark(ctx);
    };
    canvas.pixlstashMark = true;
}

// --- the panel ----------------------------------------------------------------

function wireOf(step) {
    const end = (text) => el("span", {
        textContent: text,
        style: "border:1px solid var(--border-color);background:var(--bg-color);border-radius:6px;padding:5px 7px;line-height:1.35;",
    });
    const row = el("div", { style: "display:flex;align-items:center;margin:12px 0 0;font-size:12px;color:var(--input-text);" });
    row.append(end(step.wire_from), el("i", { style: "flex:1;min-width:12px;height:3px;background:#81c784;" }), end(step.wire_to));
    return row;
}

function stepRow(step, number, now) {
    const row = el("li", {
        style: "display:flex;gap:12px;padding:10px;border-radius:8px;border:1px solid " +
            (now ? "var(--border-color);background:var(--comfy-input-bg);" : "transparent;"),
    });
    if (now) row.setAttribute("aria-current", "step");
    const mark = el("span", {
        style: "width:24px;height:24px;flex:none;border-radius:999px;display:grid;place-items:center;font-size:12px;font-weight:600;" +
            `border:1px solid ${step.done ? GREEN : now ? AMBER : "var(--border-color)"};` +
            `background:${step.done ? GREEN : now ? AMBER : "none"};color:${step.done || now ? "#fff" : "var(--input-text)"};`,
    });
    mark.append(step.done ? icon("check") : String(number));
    if (step.done) mark.setAttribute("aria-label", "Done");
    const text = el("div", { style: "min-width:0;flex:1;" });
    text.append(el("b", {
        textContent: step.title,
        style: `font-weight:500;line-height:24px;color:var(${step.done ? "--descrip-text" : "--input-text"});`,
    }));
    if (!step.done) text.append(el("p", { textContent: step.text, style: "margin:4px 0 0;font-size:13px;" }));
    if (now && step.wire_from) text.append(wireOf(step));
    if (now && step.node_id) {
        const show = el("button", {
            type: "button",
            style: "display:inline-flex;align-items:center;gap:6px;height:28px;margin-top:12px;padding:0 12px;font-size:13px;" +
                "border:1px solid var(--border-color);border-radius:6px;background:var(--bg-color);color:var(--input-text);cursor:pointer;",
            onclick: () => {
                const node = shownNode(step.node_id, app.canvas.graph) ?? shownNode(step.node_id, rootGraph());
                if (!node) return;
                if (node.graph && node.graph !== app.canvas.graph) app.canvas.setGraph?.(node.graph);
                app.canvas.centerOnNode(node);
                app.canvas.setDirty?.(true, true);
            },
        });
        show.append(icon("map-marker"), "Show the node");
        text.append(show);
    }
    row.append(mark, text);
    return row;
}

function paint() {
    app.canvas?.setDirty?.(true, true);
    linkMessage();
    if (!host) return;
    const panel = el("div", {
        style: "height:100%;display:flex;flex-direction:column;background:var(--comfy-menu-bg);color:var(--descrip-text);",
    });
    const header = el("header", {
        style: "height:44px;flex:none;display:flex;align-items:center;gap:8px;padding:0 16px;" +
            "border-bottom:1px solid var(--border-color);color:var(--input-text);font-weight:600;",
    });
    header.append(
        el("img", { src: LOGO, alt: "", width: 18, height: 18 }), "PixlStash guide",
        closeButton(() => app.extensionManager.sidebarTab?.toggleSidebarTab?.(TAB)),
    );
    const body = el("div", { style: "flex:1;min-height:0;overflow-y:auto;padding:16px;" });
    const say = (words) => body.append(el("p", { textContent: words, style: "margin:0;font-size:13px;" }));
    const steps = stepsOf();
    if (!operationOf()) say("This workflow was not opened with Clone & edit, so there is no guide for it.");
    else if (guide?.error) say(guide.error);
    else if (!guide) say("Checking the workflow…");
    else {
        const name = app.extensionManager?.workflow?.activeWorkflow?.filename ?? "This workflow";
        const now = currentStep(steps);
        body.append(
            el("h2", { textContent: guide.title, style: "margin:0;font-size:18px;font-weight:600;color:var(--input-text);" }),
            el("p", {
                textContent: `${name} · ${steps.filter((s) => s.done).length} of ${steps.length} done`,
                style: "margin:4px 0 0;font-size:13px;",
            }),
        );
        const list = el("ol", { style: "margin:20px 0 0;padding:0;list-style:none;display:grid;gap:8px;" });
        list.append(...steps.map((step, at) => stepRow(step, at + 1, at === now)));
        body.append(list);
    }
    panel.append(header, body);
    const link = operationOf() && guideLink("Open this guide in a tab");
    if (link) {
        const footer = el("footer", { style: "flex:none;padding:14px 16px;border-top:1px solid var(--border-color);font-size:13px;" });
        footer.append(link);
        panel.append(footer);
    }
    host.replaceChildren(panel);
}

/** Put the guide's button in the sidebar, the first time a canvas has one. */
function register() {
    if (registered || typeof app.extensionManager?.registerSidebarTab !== "function") return registered;
    app.extensionManager.registerSidebarTab({
        id: TAB,
        icon: "pi pi-book",
        title: "PixlStash guide",
        tooltip: "The steps to change this workflow for PixlStash",
        type: "custom",
        render(element) {
            host = element;
            hookCanvas();
            paint();
            checkSoon(0);
        },
        destroy() {
            host = null;
            app.canvas?.setDirty?.(true, true);
        },
    });
    return (registered = true);
}

/** Open the panel; false where this ComfyUI has no sidebar for it. */
function open() {
    if (!register()) return false;
    const tabs = app.extensionManager.sidebarTab;
    if (!tabs) return false;
    if (tabs.activeSidebarTabId !== TAB) tabs.toggleSidebarTab(TAB);
    return true;
}

// --- asking PixlStash ---------------------------------------------------------

async function ask(operation) {
    const token = apiToken();
    if (!token) return { error: `The steps cannot be checked: no PixlStash API token is set. ${TOKEN_FIX}` };
    try {
        // Throws on a node with no definition (a pack not installed here).
        const { output } = await app.graphToPrompt();
        const resp = await fetch("/pixlstash/operation_steps", {
            method: "POST",
            headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
            body: JSON.stringify({ operation, output }),
        });
        const body = await resp.json().catch(() => ({}));
        if (resp.ok) return body;
        if ([404, 405].includes(resp.status) && !body.error && !body.detail) {
            // ComfyUI's own answer: its Python is from before the pack was updated.
            throw new Error("restart ComfyUI, its PixlStash nodes were updated since it started");
        }
        throw new Error(body.detail || body.error || `HTTP ${resp.status}`);
    } catch (err) {
        console.warn("[PixlStash] could not check the workflow for the guide", err);
        return { error: `The steps cannot be checked: ${err.message}.` };
    }
}

/** Ask again for the canvas showing. The last one asked is the one shown. */
export async function check() {
    const operation = operationOf();
    const mine = ++asked;
    if (!operation) {
        guide = null;
        paint();
        return;
    }
    const answer = await ask(operation);
    if (mine !== asked) return;
    guide = answer;
    paint();
}

/** Check once the canvas has been still for a moment, and only if it is seen. */
function checkSoon(delay = CHECK_DELAY_MS) {
    clearTimeout(timer);
    if (!host) return;
    timer = setTimeout(() => void check(), delay);
}

// --- the message --------------------------------------------------------------

function showMessage(why, panelOpen) {
    box?.remove();
    box = el("div", {
        id: "pixlstash-guide-message",
        style: "position:absolute;top:16px;right:16px;z-index:11;pointer-events:auto;box-sizing:border-box;" +
            "width:min(400px,calc(100% - 32px));padding:14px 16px;border-radius:8px;font-size:14px;line-height:1.5;" +
            "background:var(--comfy-menu-bg);color:var(--descrip-text);border:1px solid var(--border-color);" +
            "box-shadow:0 8px 28px rgba(0,0,0,.5);",
    });
    box.setAttribute("role", "status");
    const head = el("div", {
        style: "display:flex;align-items:center;gap:8px;margin:0 0 6px;font-weight:600;color:var(--input-text);",
    });
    head.append(
        el("img", { src: LOGO, alt: "", width: 16, height: 16 }), "You are editing your own copy",
        closeButton(() => { box?.remove(); box = null; }),
    );
    const side = app.ui.settings.getSettingValue("Comfy.Sidebar.Location", "left") === "right" ? "right" : "left";
    const words = [
        why && `PixlStash could not convert it. ${why}`,
        panelOpen && `The steps are in the PixlStash panel on the ${side}.`,
    ].filter(Boolean).join(" ");
    box.append(head, el("p", { textContent: words || "Change it, then save it: it goes back to PixlStash.", style: "margin:0;" }));
    linkMessage();
    // Over the canvas, clear of the side panels, as the link sign is.
    (document.querySelector(".graph-canvas-panel") ?? document.body).append(box);
}

/** Give the message its link once PixlStash has said where the guide is. */
function linkMessage() {
    if (!box || box.pixlstashLinked) return;
    const link = guide?.label && guideLink(`Open the ${guide.label} guide`);
    if (!link) return;
    link.style.marginTop = "10px";
    box.append(link);
    box.pixlstashLinked = true;
}

linkEvents.addEventListener("saved", paint);
linkEvents.addEventListener("guide", ({ detail: why }) => {
    // Opening the panel asks for the steps too: whichever answer stands, it
    // gives the message its link (`linkMessage`).
    showMessage(why, open());
    void check();
});

app.registerExtension({
    name: "ComfyUI.PixlStash.GuidePanel",

    // Another tab, or a reload: the panel follows the canvas.
    afterConfigureGraph() {
        if (operationOf()) register();
        guide = null;
        paint();
        checkSoon(0);
    },

    async setup() {
        api.addEventListener("graphChanged", () => checkSoon());
    },
});
