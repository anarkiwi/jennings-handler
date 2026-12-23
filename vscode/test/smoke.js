"use strict";

const assert = require("node:assert/strict");
const { EventEmitter, on } = require("node:events");
const path = require("node:path");
const vscode = require("vscode");

exports.run = async function () {
    const [folder] = vscode.workspace.workspaceFolders;
    const source = path.join(folder.uri.fsPath, "demo.acme");
    const document = await vscode.workspace.openTextDocument(source);
    assert.equal(document.languageId, "jennings-acme");
    const breakpoint = new vscode.SourceBreakpoint(
        new vscode.Location(document.uri, new vscode.Position(6, 0)), true, "x==2"
    );
    const events = new EventEmitter();
    const stops = on(events, "stop");
    const closing = new Set();
    const tracker = vscode.debug.registerDebugAdapterTrackerFactory("jennings", {
        createDebugAdapterTracker(session) {
            let stopped;
            return {
                onDidSendMessage(message) {
                    if (message.event === "stopped") {
                        stopped = message.body;
                    } else if (message.type === "response" && !message.success) {
                        events.emit("error", new Error(message.command + " " + message.message));
                    } else if (stopped && message.command === "stackTrace") {
                        events.emit("stop", session, stopped, message.body.stackFrames);
                        stopped = undefined;
                    }
                },
                onError(error) {
                    if (!closing.has(session.id)) events.emit("error", error);
                }
            };
        }
    });

    let active;
    async function stopped(reason) {
        const { value: [session, event, stackFrames] } = await stops.next();
        active = session;
        assert.equal(event.reason, reason);
        assert.equal(event.threadId, 1);
        assert.equal(stackFrames[0].source.path, source);
        return stackFrames;
    }

    const launch = {
        type: "jennings",
        name: "Jennings smoke",
        request: "launch",
        source,
        program: path.join(folder.uri.fsPath, "demo.prg"),
        entry: "1000",
        stub: true,
        stopOnEntry: true
    };

    try {
        console.log("1/6 Launching Jennings with a conditional ACME source breakpoint");
        vscode.debug.addBreakpoints([breakpoint]);
        assert.equal(await vscode.debug.startDebugging(folder, launch), true);
        const [entry] = await stopped("entry");
        assert.equal(entry.instructionPointerReference, "0x1000");
        assert.equal(entry.line, 2);
        console.log("2/6 Continuing to the second call");
        await active.customRequest("continue", { threadId: 1 });
        const [current, caller] = await stopped("breakpoint");
        assert.equal(current.line, 7);
        assert.equal(caller.line, 5);
        assert.equal(current.instructionPointerReference, "0x100c");
        console.log("3/6 Reading memory and evaluating the current frame");
        const memory = await active.customRequest("readMemory", {
            memoryReference: "0x0400", count: 1
        });
        assert.deepEqual(Buffer.from(memory.data, "base64"), Buffer.from([2]));
        const result = await active.customRequest("evaluate", { expression: "x", frameId: current.id });
        assert.equal(Number(result.result), 2);
        console.log("4/6 Saving native state and closing the adapter");
        const resume = path.join(folder.uri.fsPath, "demo.jhs");
        const saved = await active.customRequest("jennings/checkpoint", { path: resume });
        assert.ok(saved.cycle > saved.start);
        const original = active.id;
        closing.add(original);
        await vscode.debug.stopDebugging(active);
        active = undefined;

        console.log("5/6 Restoring the stack, memory and registers in a new session");
        assert.equal(await vscode.debug.startDebugging(folder, { ...launch, resume }), true);
        const [restored, parent] = await stopped("entry");
        assert.notEqual(active.id, original);
        assert.equal(restored.instructionPointerReference, current.instructionPointerReference);
        assert.equal(parent.instructionPointerReference, caller.instructionPointerReference);
        const again = await active.customRequest("readMemory", {
            memoryReference: "0x0400", count: 1
        });
        assert.equal(again.data, memory.data);
        const x = await active.customRequest("evaluate", { expression: "x", frameId: restored.id });
        assert.equal(x.result, result.result);

        console.log("6/6 Reversing one instruction from restored history to the caller");
        await active.customRequest("stepBack", { threadId: 1 });
        const [previous] = await stopped("step");
        assert.equal(previous.instructionPointerReference, "0x1006");
        assert.equal(previous.line, 5);
    } finally {
        if (active) await vscode.debug.stopDebugging(active);
        tracker.dispose();
        vscode.debug.removeBreakpoints([breakpoint]);
        await stops.return();
    }
    const result = "Jennings extension-host smoke passed on VS Code " + vscode.version + "\n";
    await vscode.workspace.fs.writeFile(vscode.Uri.joinPath(folder.uri, "passed"), Buffer.from(result));
};
