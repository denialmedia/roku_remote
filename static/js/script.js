let currentApps = [];
let appPreferences = {order: [], hidden: []};
let customizingApps = false;
let keypressQueue = Promise.resolve();

async function requestJSON(url, options = {}) {
    const response = await fetch(url, options);
    let data;
    try {
        data = await response.json();
    } catch (error) {
        throw new Error(`Unexpected response (${response.status})`);
    }

    if (!response.ok || data.status === 'error' || data.error) {
        throw new Error(data.message || data.error || `Request failed (${response.status})`);
    }
    return data;
}

function showToast(message) {
    const toast = document.createElement('div');
    toast.className = 'toast-message';
    toast.innerHTML = `<i class="fas fa-exclamation-circle"></i><span></span>`;
    toast.querySelector('span').textContent = message;
    document.body.appendChild(toast);
    window.setTimeout(() => toast.remove(), 3500);
}

function formatTime(timestamp) {
    if (!timestamp) {
        return 'Not refreshed yet';
    }
    return `Last refreshed ${new Date(timestamp).toLocaleString()}`;
}

function createDeviceCard(device) {
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'device-item';
    card.addEventListener('click', () => {
        window.location.href = `/remote/${encodeURIComponent(device.ip)}`;
    });

    const heading = document.createElement('h3');
    heading.innerHTML = '<i class="fas fa-tv"></i>';
    heading.append(document.createTextNode(device.name));
    card.appendChild(heading);

    const details = [
        ['fa-microchip', device.model],
        ['fa-network-wired', device.ip],
        ['fa-clock', device.stale ? 'Saved device — not seen in the latest refresh window' : 'Recently seen'],
    ];

    details.forEach(([icon, text]) => {
        const row = document.createElement('p');
        row.innerHTML = `<i class="fas ${icon}"></i>`;
        row.append(document.createTextNode(text));
        card.appendChild(row);
    });

    if (device.supports_power) {
        const capability = document.createElement('span');
        capability.className = 'device-capability';
        capability.innerHTML = '<i class="fas fa-power-off"></i> TV power control';
        card.appendChild(capability);
    }
    return card;
}

function renderDevices(payload) {
    const deviceList = document.getElementById('deviceList');
    const status = document.getElementById('deviceCacheStatus');
    if (!deviceList || !status) {
        return;
    }

    deviceList.replaceChildren();
    payload.devices.forEach(device => deviceList.appendChild(createDeviceCard(device)));

    if (payload.devices.length === 0) {
        const empty = document.createElement('div');
        empty.className = 'status-message';
        empty.innerHTML = '<i class="fas fa-exclamation-circle"></i> No Roku devices found. Try Refresh now.';
        deviceList.appendChild(empty);
    }

    status.textContent = payload.refreshing
        ? `${formatTime(payload.last_updated_at)} · refreshing in the background…`
        : `${formatTime(payload.last_updated_at)} · saved devices expire after 14 days unseen`;
}

async function loadDevices(force = false, button = null) {
    const loading = document.getElementById('loading');
    if (loading) {
        loading.hidden = false;
    }
    if (button) {
        button.disabled = true;
    }

    try {
        const payload = await requestJSON(force ? '/devices/refresh' : '/devices', {
            method: force ? 'POST' : 'GET',
        });
        renderDevices(payload);
    } catch (error) {
        const deviceList = document.getElementById('deviceList');
        if (deviceList) {
            deviceList.innerHTML = '<div class="status-message"><i class="fas fa-exclamation-triangle"></i> Device refresh failed</div>';
        }
        showToast(error.message);
    } finally {
        if (loading) {
            loading.hidden = true;
        }
        if (button) {
            button.disabled = false;
        }
    }
}

function scanDevices(button) {
    return loadDevices(true, button);
}

function currentIp() {
    return document.getElementById('ipAddress').textContent.trim();
}

async function sendCommand(command, button = null) {
    if (button) {
        button.classList.add('command-sent');
    }
    try {
        await requestJSON('/command', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ip: currentIp(), command}),
        });
    } catch (error) {
        showToast(error.message);
    } finally {
        if (button) {
            window.setTimeout(() => button.classList.remove('command-sent'), 180);
        }
    }
}

function sendText(text) {
    keypressQueue = keypressQueue
        .then(() => requestJSON('/keypress', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ip: currentIp(), text}),
        }))
        .catch(error => showToast(error.message));
    return keypressQueue;
}

async function openNativeRokuSearch(button) {
    button.classList.add('command-sent');
    button.disabled = true;
    try {
        await requestJSON('/search/open', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({ip: currentIp()}),
        });
    } catch (error) {
        showToast(error.message);
    } finally {
        button.disabled = false;
        window.setTimeout(() => button.classList.remove('command-sent'), 180);
    }
}

async function loadDeviceSwitcher() {
    const switcher = document.getElementById('deviceSwitcher');
    if (!switcher) {
        return;
    }

    const ip = currentIp();
    try {
        const payload = await requestJSON('/devices');
        switcher.replaceChildren();

        payload.devices.forEach(device => {
            const option = document.createElement('option');
            option.value = device.ip;
            option.textContent = `${device.name} (${device.ip})`;
            option.selected = device.ip === ip;
            switcher.appendChild(option);
        });

        const selectedDevice = payload.devices.find(device => device.ip === ip);
        if (!selectedDevice) {
            const option = document.createElement('option');
            option.value = ip;
            option.textContent = ip;
            option.selected = true;
            switcher.appendChild(option);
        } else {
            document.getElementById('deviceName').textContent = selectedDevice.name;
            document.querySelectorAll('.power-control').forEach(button => {
                button.hidden = !selectedDevice.supports_power;
            });
        }
    } catch (error) {
        showToast(`Could not load saved devices: ${error.message}`);
    }

    switcher.addEventListener('change', () => {
        window.location.href = `/remote/${encodeURIComponent(switcher.value)}`;
    });
}

function initializeKeyboardPassthrough() {
    const input = document.getElementById('keyboardInput');
    if (!input) {
        return;
    }

    const specialKeys = {
        ArrowUp: 'up',
        ArrowDown: 'down',
        ArrowLeft: 'left',
        ArrowRight: 'right',
        Enter: 'enter',
        Backspace: 'backspace',
    };

    input.addEventListener('keydown', event => {
        const command = specialKeys[event.key];
        if (command) {
            event.preventDefault();
            sendCommand(command);
        }
    });

    input.addEventListener('input', () => {
        const text = input.value;
        input.value = '';
        if (text) {
            sendText(text);
        }
    });

    document.addEventListener('keydown', event => {
        if (event.target.closest('input, select, button, textarea')) {
            return;
        }
        const shortcuts = {
            ArrowUp: 'up',
            ArrowDown: 'down',
            ArrowLeft: 'left',
            ArrowRight: 'right',
            Enter: 'select',
            ' ': 'play',
        };
        const command = shortcuts[event.key];
        if (command) {
            event.preventDefault();
            sendCommand(command);
        }
    });
}

function preferencesKey() {
    return `rokuQuickLaunch:${currentIp()}`;
}

function loadAppPreferences() {
    try {
        const saved = JSON.parse(window.localStorage.getItem(preferencesKey()));
        if (saved && Array.isArray(saved.order) && Array.isArray(saved.hidden)) {
            return {
                order: saved.order.map(String),
                hidden: saved.hidden.map(String),
            };
        }
    } catch (error) {
        console.warn('Could not load quick-launch preferences', error);
    }
    return {order: [], hidden: []};
}

function saveAppPreferences() {
    window.localStorage.setItem(preferencesKey(), JSON.stringify(appPreferences));
}

function normalizeAppPreferences() {
    const appIds = currentApps.map(app => String(app.id));
    appPreferences.order = [
        ...appPreferences.order.filter(id => appIds.includes(id)),
        ...appIds.filter(id => !appPreferences.order.includes(id)),
    ];
    appPreferences.hidden = appPreferences.hidden.filter(id => appIds.includes(id));
    saveAppPreferences();
}

function orderedApps() {
    const positions = new Map(appPreferences.order.map((id, index) => [id, index]));
    return [...currentApps].sort((left, right) => (
        positions.get(String(left.id)) - positions.get(String(right.id))
    ));
}

function smallControl(icon, label, handler, disabled = false) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'app-edit-button';
    button.title = label;
    button.setAttribute('aria-label', label);
    button.disabled = disabled;
    button.innerHTML = `<i class="fas ${icon}"></i>`;
    button.addEventListener('click', handler);
    return button;
}

function createAppTile(app, visibleIndex, visibleCount) {
    const tile = document.createElement('div');
    tile.className = 'app-tile';

    const launchButton = document.createElement('button');
    launchButton.type = 'button';
    launchButton.className = 'app-button';
    launchButton.disabled = customizingApps;
    launchButton.addEventListener('click', () => launchApp(app.id));

    const image = document.createElement('img');
    image.src = app.icon_url;
    image.alt = '';
    image.addEventListener('error', () => image.remove());
    const name = document.createElement('span');
    name.textContent = app.name;
    launchButton.append(image, name);
    tile.appendChild(launchButton);

    if (customizingApps) {
        const controls = document.createElement('div');
        controls.className = 'app-edit-controls';
        controls.append(
            smallControl('fa-arrow-left', `Move ${app.name} left`, () => moveApp(app.id, -1), visibleIndex === 0),
            smallControl('fa-eye-slash', `Hide ${app.name}`, () => hideApp(app.id)),
            smallControl('fa-arrow-right', `Move ${app.name} right`, () => moveApp(app.id, 1), visibleIndex === visibleCount - 1),
        );
        tile.appendChild(controls);
    }
    return tile;
}

function renderApps() {
    const appsContainer = document.getElementById('apps-container');
    const hiddenSection = document.getElementById('hiddenAppsSection');
    const hiddenContainer = document.getElementById('hiddenAppsContainer');
    if (!appsContainer) {
        return;
    }

    const apps = orderedApps();
    const visibleApps = apps.filter(app => !appPreferences.hidden.includes(String(app.id)));
    const hiddenApps = apps.filter(app => appPreferences.hidden.includes(String(app.id)));
    appsContainer.replaceChildren();

    visibleApps.forEach((app, index) => {
        appsContainer.appendChild(createAppTile(app, index, visibleApps.length));
    });
    if (visibleApps.length === 0) {
        const empty = document.createElement('div');
        empty.className = 'loading-apps';
        empty.textContent = customizingApps ? 'All apps are hidden.' : 'No quick-launch apps selected.';
        appsContainer.appendChild(empty);
    }

    hiddenSection.hidden = !customizingApps;
    hiddenContainer.replaceChildren();
    if (hiddenApps.length === 0) {
        hiddenContainer.textContent = 'No hidden apps.';
    } else {
        hiddenApps.forEach(app => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'restore-app-button';
            button.innerHTML = '<i class="fas fa-eye"></i>';
            button.append(document.createTextNode(` Show ${app.name}`));
            button.addEventListener('click', () => showApp(app.id));
            hiddenContainer.appendChild(button);
        });
    }
}

async function loadApps() {
    const appsContainer = document.getElementById('apps-container');
    if (!appsContainer) {
        return;
    }
    try {
        currentApps = await requestJSON(`/apps/${encodeURIComponent(currentIp())}`);
        appPreferences = loadAppPreferences();
        normalizeAppPreferences();
        renderApps();
    } catch (error) {
        appsContainer.innerHTML = '<div class="loading-apps">Could not load apps</div>';
        showToast(error.message);
    }
}

async function launchApp(appId) {
    try {
        await requestJSON(`/launch/${encodeURIComponent(currentIp())}/${encodeURIComponent(appId)}`, {
            method: 'POST',
        });
    } catch (error) {
        showToast(error.message);
    }
}

function toggleCustomizeApps() {
    customizingApps = !customizingApps;
    const button = document.getElementById('customizeAppsButton');
    const hint = document.getElementById('appsHint');
    button.classList.toggle('active', customizingApps);
    button.innerHTML = customizingApps
        ? '<i class="fas fa-check"></i> Done'
        : '<i class="fas fa-sliders"></i> Customize';
    hint.textContent = customizingApps
        ? 'Use the arrows to reorder apps, or hide apps you do not use.'
        : 'Choose an app to launch it.';
    renderApps();
}

function moveApp(appId, offset) {
    const id = String(appId);
    const visibleOrder = orderedApps()
        .filter(app => !appPreferences.hidden.includes(String(app.id)))
        .map(app => String(app.id));
    const index = visibleOrder.indexOf(id);
    const destination = index + offset;
    if (index < 0 || destination < 0 || destination >= visibleOrder.length) {
        return;
    }
    [visibleOrder[index], visibleOrder[destination]] = [visibleOrder[destination], visibleOrder[index]];
    const hiddenOrder = appPreferences.order.filter(app => appPreferences.hidden.includes(app));
    appPreferences.order = [...visibleOrder, ...hiddenOrder];
    saveAppPreferences();
    renderApps();
}

function hideApp(appId) {
    const id = String(appId);
    if (!appPreferences.hidden.includes(id)) {
        appPreferences.hidden.push(id);
        saveAppPreferences();
        renderApps();
    }
}

function showApp(appId) {
    const id = String(appId);
    appPreferences.hidden = appPreferences.hidden.filter(hiddenId => hiddenId !== id);
    saveAppPreferences();
    renderApps();
}

document.addEventListener('DOMContentLoaded', () => {
    if (document.getElementById('deviceList')) {
        loadDevices();
    }
    if (document.getElementById('deviceSwitcher')) {
        loadDeviceSwitcher();
        initializeKeyboardPassthrough();
        loadApps();
    }
});
