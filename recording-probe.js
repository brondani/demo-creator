const fs = require('node:fs');
const path = require('node:path');
const vscode = require('vscode');

const local = name => path.join(__dirname, name);

function report(name, status) {
    const destination = local(name);
    fs.writeFileSync(destination + '.tmp', JSON.stringify(status));
    fs.renameSync(destination + '.tmp', destination);
}

async function wait(name) {
    while (!fs.existsSync(local(name))) {
        await new Promise(resolve => setTimeout(resolve, 100));
    }
}

async function stage(name, operation) {
    try {
        await operation();
        report(name, {ok: true});
        return true;
    } catch (error) {
        report(name, {ok: false, error: String(error)});
        return false;
    }
}

exports.run = async () => {
    const {id, version, scenes} = JSON.parse(fs.readFileSync(local('target.json'), 'utf8'));
    const active = await stage('ready.json', async () => {
        const extension = vscode.extensions.getExtension(id);
        if (!extension || extension.packageJSON.version !== version) {
            throw new Error(`expected ${id}@${version} in the extension host`);
        }
        await extension.activate();
        if (!extension.isActive) {
            throw new Error(`${id} did not become active`);
        }
    });
    if (!active || !scenes.length) {
        return;
    }
    for (const [index, scene] of scenes.entries()) {
        await wait(`focus-${index}`);
        const focused = await stage(`focused-${index}.json`, async () => {
            if (scene.file) {
                const document = await vscode.workspace.openTextDocument(vscode.Uri.file(scene.file));
                await vscode.window.showTextDocument(document);
            }
        });
        if (!focused) {
            break;
        }
        await wait(`run-${index}`);
        const done = await stage(`done-${index}.json`, async () => {
            await vscode.commands.executeCommand(scene.command);
        });
        if (!done) {
            break;
        }
    }
    // VS Code closes the extension test window when run() returns.
    await wait('finished');
};
