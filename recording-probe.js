const fs = require('node:fs');
const path = require('node:path');
const vscode = require('vscode');

const local = name => path.join(__dirname, name);

exports.run = async () => {
    const {id, version, recording} = JSON.parse(fs.readFileSync(local('target.json'), 'utf8'));
    let result;
    try {
        const extension = vscode.extensions.getExtension(id);
        if (!extension || extension.packageJSON.version !== version) {
            throw new Error(`expected ${id}@${version} in the extension host`);
        }
        await extension.activate();
        if (!extension.isActive) {
            throw new Error(`${id} did not become active`);
        }
        result = {ok: true, manifest: extension.packageJSON};
    } catch (error) {
        result = {ok: false, error: String(error)};
    }
    fs.writeFileSync(local('ready.tmp'), JSON.stringify(result));
    fs.renameSync(local('ready.tmp'), local('ready.json'));
    while (recording && result.ok && !fs.existsSync(local('finished'))) {
        await new Promise(resolve => setTimeout(resolve, 100));
    }
};
