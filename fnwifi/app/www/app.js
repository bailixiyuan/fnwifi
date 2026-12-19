(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const els = {
    statusPill: $("statusPill"),
    statusText: $("statusText"),
    heroState: $("heroState"),
    heroSub: $("heroSub"),
    wifiOrb: $("wifiOrb"),
    metaSsid: $("metaSsid"),
    metaBand: $("metaBand"),
    metaIp: $("metaIp"),
    metaUplink: $("metaUplink"),
    netWarning: $("netWarning"),
    netWarningText: $("netWarningText"),
    actionCaption: $("actionCaption"),
    configForm: $("configForm"),
    ssid: $("ssid"),
    password: $("password"),
    togglePass: $("togglePass"),
    generatePass: $("generatePass"),
    bandSeg: $("bandSeg"),
    bandTip: $("bandTip"),
    channel: $("channel"),
    channelTip: $("channelTip"),
    ifaceField: $("ifaceField"),
    iface: $("iface"),
    ifaceTip: $("ifaceTip"),
    autoStart: $("autoStart"),
    primaryBtn: $("primaryBtn"),
    saveBtn: $("saveBtn"),
    formNote: $("formNote"),
    configHint: $("configHint"),
    clientCount: $("clientCount"),
    clientTable: $("clientTable"),
    clientBody: $("clientBody"),
    clientsEmpty: $("clientsEmpty"),
    refreshBtn: $("refreshBtn"),
    footerInfo: $("footerInfo"),
    toast: $("toast"),
    qrLive: $("qrLive"),
    qrMount: $("qrMount"),
    qrPlaceholder: $("qrPlaceholder"),
    qrSsid: $("qrSsid"),
    qrBand: $("qrBand"),
    openQrBtn: $("openQrBtn"),
    qrSheet: $("qrSheet"),
    qrBackdrop: $("qrBackdrop"),
    qrModalMount: $("qrModalMount"),
    qrModalSsid: $("qrModalSsid"),
    qrModalPass: $("qrModalPass"),
    qrSheetTitle: $("qrSheetTitle"),
    closeQrBtn: $("closeQrBtn"),
    copySsidBtn: $("copySsidBtn"),
    copyPassBtn: $("copyPassBtn"),
    toggleQrPass: $("toggleQrPass"),
  };

  const API = (() => {
    let base = window.location.pathname.replace(/\/+$/, "");
    base = base.replace(/\/index\.html$/, "");
    return base + "/api";
  })();

  const state = {
    data: null,
    active: false,
    busy: false,
    busyAction: null,
    band: "bg",
    toastTimer: null,
    loaded: false,
    qrPayload: "",
    qrSheetOpen: false,
    qrPassVisible: false,
    lastFocus: null,
    interfaces: [],
  };

  function toast(message, kind = "") {
    els.toast.textContent = message;
    els.toast.className = "toast show" + (kind === "error" ? " is-error" : "");
    window.clearTimeout(state.toastTimer);
    state.toastTimer = window.setTimeout(() => {
      els.toast.classList.remove("show");
    }, 3600);
  }

  async function api(path, options = {}) {
    const opts = {
      ...options,
      cache: "no-store",
      headers: {
        Accept: "application/json",
        ...(options.headers || {}),
      },
    };
    if (options.body) {
      opts.headers["Content-Type"] = "application/json";
    }
    let response;
    try {
      response = await fetch(API + path, opts);
    } catch (err) {
      throw new Error("连接热点服务失败，请确认应用正在运行");
    }
    let payload = null;
    const text = await response.text();
    try {
      payload = text ? JSON.parse(text) : null;
    } catch (err) {
      throw new Error("热点服务返回了无法解析的数据");
    }
    if (!response.ok) {
      throw new Error((payload && payload.error) || `请求失败（${response.status}）`);
    }
    if (!payload) {
      throw new Error("热点服务没有返回结果");
    }
    return payload;
  }

  /* QR code ------------------------------------------------------------- */

  // Escape the fields that have a defined meaning in the WIFI: URI scheme.
  function escapeWifiValue(value) {
    return String(value == null ? "" : value).replace(/([\\;,":])/g, "\\$1");
  }

  function buildWifiPayload(ssid, password) {
    // T:WPA covers WPA/WPA2-Personal, which is what hostapd advertises.
    return `WIFI:T:WPA;S:${escapeWifiValue(ssid)};P:${escapeWifiValue(password)};;`;
  }

  function qrSvg(text) {
    if (typeof window.qrcode !== "function") {
      throw new Error("二维码组件未加载");
    }
    const qr = window.qrcode(0, "M");
    qr.addData(text, "Byte");
    qr.make();
    const count = qr.getModuleCount();
    const quiet = 4;
    const total = count + quiet * 2;
    let path = "";
    for (let row = 0; row < count; row += 1) {
      for (let col = 0; col < count; col += 1) {
        if (qr.isDark(row, col)) {
          path += `M${col + quiet} ${row + quiet}h1v1h-1z`;
        }
      }
    }
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${total} ${total}" role="img" aria-hidden="true"><rect width="${total}" height="${total}" fill="#ffffff"/><path d="${path}" fill="#151517"/></svg>`;
  }

  function setQrContainer(container, text) {
    if (!container) return;
    if (!text) {
      container.replaceChildren();
      return;
    }
    container.innerHTML = qrSvg(text);
  }

  function currentSsid() {
    return (state.data && state.data.ssid) || "";
  }

  function currentPassword() {
    return (state.data && state.data.password) || "";
  }

  function qrAvailable() {
    return Boolean(state.active && currentSsid() && currentPassword());
  }

  function updateQrCard() {
    const active = qrAvailable();
    const ssid = currentSsid();
    const password = currentPassword();
    const payload = active ? buildWifiPayload(ssid, password) : "";

    els.qrLive.textContent = active ? "已开启" : "待开启";
    els.qrLive.classList.toggle("is-on", active);
    els.qrSsid.textContent = ssid || "—";
    els.qrSsid.title = ssid || "";
    els.qrBand.textContent = active
      ? `WPA2 · ${state.data && state.data.band === "a" ? "5 GHz" : "2.4 GHz"}`
      : "WPA2-Personal";
    els.qrMount.hidden = !active;
    els.qrPlaceholder.classList.toggle("hidden", active);
    els.openQrBtn.disabled = !active;
    els.openQrBtn.textContent = active ? "放大并复制密码" : "开启热点后可扫码";

    if (!active) {
      state.qrPayload = "";
      els.qrMount.replaceChildren();
      return;
    }

    const changed = state.qrPayload !== payload;
    state.qrPayload = payload;
    if (changed || !els.qrMount.querySelector("svg")) {
      try {
        setQrContainer(els.qrMount, payload);
      } catch (err) {
        console.error("QR code render failed:", err);
        state.qrPayload = "";
        els.qrMount.replaceChildren();
        els.qrMount.hidden = true;
        els.qrPlaceholder.classList.remove("hidden");
        els.openQrBtn.disabled = true;
        els.qrLive.textContent = "二维码不可用";
        els.qrLive.classList.remove("is-on");
        return;
      }
    }
    if (state.qrSheetOpen) updateQrSheet();
  }

  function updateQrSheet() {
    if (!qrAvailable()) return;
    const ssid = currentSsid();
    const password = currentPassword();
    els.qrModalSsid.textContent = ssid;
    els.qrModalPass.textContent = state.qrPassVisible ? password : "••••••••••••";
    els.toggleQrPass.textContent = state.qrPassVisible ? "隐藏" : "显示";
    els.toggleQrPass.setAttribute("aria-label", state.qrPassVisible ? "隐藏密码" : "显示密码");
    try {
      setQrContainer(els.qrModalMount, buildWifiPayload(ssid, password));
    } catch (err) {
      console.error("QR code render failed:", err);
      els.qrModalMount.replaceChildren();
    }
  }

  function openQrSheet() {
    if (!qrAvailable()) {
      toast("请先开启热点，再扫码连接", "error");
      return;
    }
    state.qrPassVisible = false;
    state.qrSheetOpen = true;
    state.lastFocus = document.activeElement;
    els.qrSheet.classList.remove("hidden");
    els.qrSheet.setAttribute("aria-hidden", "false");
    document.body.classList.add("sheet-open");
    updateQrSheet();
    window.setTimeout(() => els.closeQrBtn.focus(), 30);
  }

  function closeQrSheet() {
    if (!state.qrSheetOpen) return;
    state.qrSheetOpen = false;
    els.qrSheet.classList.add("hidden");
    els.qrSheet.setAttribute("aria-hidden", "true");
    document.body.classList.remove("sheet-open");
    if (state.lastFocus && typeof state.lastFocus.focus === "function") {
      state.lastFocus.focus();
    }
  }

  async function copyText(text, label) {
    if (!text) return;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
      } else {
        const input = document.createElement("textarea");
        input.value = text;
        input.setAttribute("readonly", "");
        input.style.position = "fixed";
        input.style.opacity = "0";
        document.body.appendChild(input);
        input.select();
        document.execCommand("copy");
        input.remove();
      }
      toast(`${label}已复制`, "ok");
    } catch (err) {
      toast("复制失败，请手动选择文本", "error");
    }
  }

  /* Form and status ----------------------------------------------------- */

  function fallbackChannels(band) {
    return band === "a" ? [36, 40, 44, 48, 149, 153, 157, 161, 165] : [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11];
  }

  function selectedInterface() {
    if (!state.interfaces.length) return null;
    return state.interfaces.find((iface) => iface.name === els.iface.value) || null;
  }

  function fiveGSupported() {
    const selected = selectedInterface();
    if (selected) {
      return Array.isArray(selected.supported_bands) && selected.supported_bands.includes("a");
    }
    if (!state.data || !Array.isArray(state.data.supported_bands)) return true;
    return state.data.supported_bands.includes("a");
  }

  function renderInterfaces(data) {
    const all = Array.isArray(data.interfaces) ? data.interfaces : [];
    const interfaces = all.filter((iface) => iface.ap !== false);
    const previous = data.iface_preferred || "";
    state.interfaces = interfaces;
    els.iface.replaceChildren();

    const auto = document.createElement("option");
    auto.value = "";
    auto.textContent = "自动选择";
    els.iface.appendChild(auto);

    interfaces.forEach((iface) => {
      const bands = Array.isArray(iface.supported_bands) ? iface.supported_bands : [];
      const labels = bands.map((band) => (band === "a" ? "5 GHz" : "2.4 GHz")).join(" / ");
      const option = document.createElement("option");
      option.value = iface.name;
      option.textContent = `${iface.name}${labels ? ` · ${labels}` : " · 无 AP 信道"}`;
      els.iface.appendChild(option);
    });

    if (previous && interfaces.some((iface) => iface.name === previous)) {
      els.iface.value = previous;
    } else {
      els.iface.value = "";
    }
    els.ifaceField.classList.toggle("hidden", interfaces.length <= 1);
    els.ifaceTip.textContent = interfaces.length > 1
      ? "检测到多张无线网卡；指定后保存，下次开启生效。"
      : "当前只有一张可用无线网卡，自动选择。";
  }

  function channelOptions() {
    const selected = selectedInterface();
    const selectedChannels = selected && selected.channels && selected.channels[state.band];
    if (Array.isArray(selectedChannels) && selectedChannels.length) {
      return selectedChannels;
    }
    const channels = state.data && state.data.channels && state.data.channels[state.band];
    return Array.isArray(channels) && channels.length ? channels : fallbackChannels(state.band);
  }

  function updateBandUI(keepChannel) {
    const is5g = state.band === "a";
    const supported = fiveGSupported();
    const buttons = els.bandSeg.querySelectorAll(".seg-btn");
    buttons.forEach((button) => {
      const isButton5g = button.dataset.band === "a";
      button.classList.toggle("active", button.dataset.band === state.band);
      button.setAttribute("aria-pressed", button.dataset.band === state.band ? "true" : "false");
      button.disabled = (isButton5g && !supported) || state.busy;
      if (isButton5g && !supported) {
        button.title = "当前设备不支持 5 GHz 热点";
      } else {
        button.removeAttribute("title");
      }
    });

    if (is5g) {
      els.bandTip.textContent = "实验性：受网卡和系统监管限制，当前设备可能不可用。";
    } else if (!supported) {
      els.bandTip.textContent = "当前无线网卡的 5 GHz AP 不可用，已固定为 2.4 GHz。";
    } else {
      els.bandTip.textContent = "兼容性更好，穿墙更强。";
    }
    els.channelTip.textContent = is5g ? "优先使用 36–48 等非 DFS 信道。" : "常用 1 / 6 / 11 三个不重叠信道。";

    const previous = keepChannel ? Number(els.channel.value) : NaN;
    const channels = channelOptions();
    els.channel.replaceChildren();
    channels.forEach((channel) => {
      const option = document.createElement("option");
      option.value = String(channel);
      option.textContent = `${channel} 信道`;
      els.channel.appendChild(option);
    });
    if (Number.isFinite(previous) && channels.includes(previous)) {
      els.channel.value = String(previous);
    } else if (state.data && channels.includes(Number(state.data.channel))) {
      els.channel.value = String(state.data.channel);
    } else {
      els.channel.value = String(channels[0]);
    }
  }

  function populateForm(data) {
    els.ssid.value = data.ssid || "";
    els.password.value = data.password || "";
    state.band = data.band === "a" ? "a" : "bg";
    if (state.band === "a" && !fiveGSupported()) {
      state.band = "bg";
    }
    els.autoStart.checked = Boolean(data.auto_start);
    renderInterfaces(data);
    updateBandUI(false);
    const channels = channelOptions();
    if (channels.includes(Number(data.channel))) {
      els.channel.value = String(data.channel);
    }
    state.loaded = true;
  }

  function updateControls() {
    const busy = state.busy;
    const active = state.active;
    document.body.classList.toggle("busy", busy);

    els.primaryBtn.disabled = busy;
    els.primaryBtn.classList.toggle("is-stop", active);
    if (busy && state.busyAction === "start") {
      els.primaryBtn.textContent = "正在开启…";
    } else if (busy && state.busyAction === "stop") {
      els.primaryBtn.textContent = "正在关闭…";
    } else if (busy && state.busyAction === "save") {
      els.primaryBtn.textContent = "正在保存…";
    } else {
      els.primaryBtn.textContent = active ? "关闭热点" : "开启热点";
    }

    els.actionCaption.textContent = busy
      ? "请稍候，正在应用网络设置"
      : active
        ? "扫码或手动输入密码即可连接"
        : "开启后即可扫码连接";

    els.saveBtn.disabled = busy;
    els.saveBtn.classList.toggle("hidden", active);
    els.refreshBtn.disabled = busy;

    const locked = busy || active;
    [els.ssid, els.password, els.channel, els.iface, els.autoStart].forEach((input) => {
      input.disabled = locked;
    });
    els.togglePass.disabled = locked;
    els.generatePass.disabled = locked;
    els.openQrBtn.disabled = busy || !qrAvailable();
    els.bandSeg.querySelectorAll(".seg-btn").forEach((button) => {
      const isButton5g = button.dataset.band === "a";
      button.disabled = locked || (isButton5g && !fiveGSupported());
    });

    els.configHint.textContent = active ? "请先关闭热点再修改" : "保存后生效";
    els.formNote.textContent = active
      ? "热点开启后配置已锁定；关闭热点后可继续修改。"
      : "热点开启后，配置会锁定；关闭热点后可继续修改。";
  }

  function setStatusError() {
    els.statusPill.className = "status-pill is-off";
    els.statusText.textContent = "状态不可用";
    els.heroState.textContent = "暂时读不到热点状态";
    els.heroSub.textContent = "请确认 fnwifi 应用正在运行，然后点击右上角刷新。";
    els.wifiOrb.className = "wifi-orb is-idle";
    els.openQrBtn.disabled = true;
    els.qrLive.textContent = "待开启";
    els.qrLive.classList.remove("is-on");
    els.qrPlaceholder.classList.remove("hidden");
    els.qrMount.replaceChildren();
  }

  function renderClients(clients) {
    const list = Array.isArray(clients) ? clients : [];
    els.clientCount.textContent = String(list.length);
    els.clientBody.replaceChildren();
    els.clientsEmpty.classList.toggle("hidden", list.length > 0);
    els.clientTable.classList.toggle("hidden", list.length === 0);

    list.forEach((client) => {
      const tr = document.createElement("tr");

      const deviceTd = document.createElement("td");
      const name = document.createElement("span");
      name.className = "client-name";
      name.textContent = client.hostname || "未知设备";
      name.title = client.hostname || "未知设备";
      const host = document.createElement("span");
      host.className = "client-host";
      host.textContent = "已连接";
      deviceTd.append(name, host);

      const ipTd = document.createElement("td");
      ipTd.className = "client-ip";
      ipTd.textContent = client.ip || "—";

      const macTd = document.createElement("td");
      macTd.className = "client-mac";
      macTd.textContent = client.mac || "—";

      const leaseTd = document.createElement("td");
      if (client.expiry === 0) {
        leaseTd.textContent = "永久";
      } else if (client.expiry) {
        try {
          leaseTd.textContent = new Date(client.expiry * 1000).toLocaleTimeString("zh-CN", {
            hour: "2-digit",
            minute: "2-digit",
          });
        } catch (err) {
          leaseTd.textContent = "—";
        }
      } else {
        leaseTd.textContent = "—";
      }

      tr.append(deviceTd, ipTd, macTd, leaseTd);
      els.clientBody.appendChild(tr);
    });
  }

  function applyStatus(data, loadForm) {
    state.data = data;
    state.active = Boolean(data.active);

    document.body.classList.toggle("hotspot-on", state.active);
    els.statusPill.className = "status-pill " + (state.active ? "is-on" : "is-off");
    els.statusText.textContent = state.active ? "热点运行中" : "热点已关闭";
    els.wifiOrb.className = "wifi-orb " + (state.active ? "is-on" : "is-idle");

    if (state.active) {
      els.heroState.textContent = "热点已开启";
      els.heroSub.textContent = "手机、平板和电脑都可以连接，NAS 会自动分配 IP 并共享上行网络。";
    } else {
      els.heroState.textContent = "热点已关闭";
      els.heroSub.textContent = "配置网络名称和密码后一键开启，连接设备即可通过 NAS 上网。";
    }

    els.metaSsid.textContent = data.ssid || "—";
    els.metaSsid.title = data.ssid || "";
    els.metaBand.textContent = `${data.band === "a" ? "5 GHz" : "2.4 GHz"} · ${data.channel}`;
    els.metaIp.textContent = data.ip || "—";
    els.metaUplink.textContent = data.uplink || "未检测到";
    els.metaUplink.title = data.uplink || "";

    if (state.active && !data.internet) {
      els.netWarning.classList.remove("hidden");
      els.netWarningText.textContent = data.uplink
        ? "已开启热点，但互联网共享规则尚未就绪；可尝试关闭后重新开启。"
        : "未检测到可用上行网络，客户端暂时无法访问互联网。";
    } else {
      els.netWarning.classList.add("hidden");
    }

    renderClients(data.clients);

    if (loadForm || !state.loaded) {
      populateForm(data);
      els.password.type = "password";
      els.togglePass.textContent = "显示";
      els.togglePass.setAttribute("aria-label", "显示密码");
    }

    updateQrCard();
    updateControls();
  }

  async function refresh(showError, loadForm = false) {
    if (state.busy) return;
    try {
      const response = await api("/status");
      if (!response.ok) {
        throw new Error(response.error || "读取热点状态失败");
      }
      applyStatus(response.data, loadForm || !state.loaded);
    } catch (err) {
      setStatusError();
      if (showError) toast(err.message, "error");
    }
  }

  function formPayload() {
    return {
      ssid: els.ssid.value.trim(),
      password: els.password.value,
      band: state.band,
      channel: Number(els.channel.value),
      iface: els.iface.value || "",
      auto_start: els.autoStart.checked,
    };
  }

  function checkForm() {
    const ssid = els.ssid.value.trim();
    if (!ssid) {
      toast("请输入 Wi-Fi 名称", "error");
      els.ssid.focus();
      return false;
    }
    if (new TextEncoder().encode(ssid).length > 32) {
      toast("Wi-Fi 名称最长 32 字节", "error");
      els.ssid.focus();
      return false;
    }
    const password = els.password.value;
    if (password.length < 8 || password.length > 63) {
      toast("Wi-Fi 密码长度需为 8–63 位", "error");
      els.password.focus();
      return false;
    }
    return true;
  }

  async function startHotspot() {
    if (state.busy || !checkForm()) return;
    state.busy = true;
    state.busyAction = "start";
    let failed = false;
    updateControls();
    try {
      const response = await api("/start", {
        method: "POST",
        body: JSON.stringify(formPayload()),
      });
      if (!response.ok) {
        throw new Error(response.error || "开启热点失败");
      }
      applyStatus(response.data, true);
      toast("热点已开启，可以扫码连接了", "ok");
    } catch (err) {
      failed = true;
      toast(err.message, "error");
    } finally {
      state.busy = false;
      state.busyAction = null;
      updateControls();
    }
    if (failed) {
      await refresh(false, true);
    }
  }

  async function stopHotspot() {
    if (state.busy) return;
    state.busy = true;
    state.busyAction = "stop";
    updateControls();
    try {
      const response = await api("/stop", {
        method: "POST",
        body: JSON.stringify({}),
      });
      if (!response.ok) {
        throw new Error(response.error || "关闭热点失败");
      }
      closeQrSheet();
      applyStatus(response.data, true);
      toast("热点已关闭", "ok");
    } catch (err) {
      toast(err.message, "error");
    } finally {
      state.busy = false;
      state.busyAction = null;
      updateControls();
    }
  }

  async function saveConfig() {
    if (state.busy || !checkForm()) return;
    state.busy = true;
    state.busyAction = "save";
    updateControls();
    try {
      const response = await api("/config", {
        method: "POST",
        body: JSON.stringify(formPayload()),
      });
      if (!response.ok) {
        throw new Error(response.error || "保存配置失败");
      }
      toast((response.data && response.data.message) || "配置已保存", "ok");
      const latest = await api("/status");
      if (latest) {
        applyStatus(latest.data, true);
      }
    } catch (err) {
      toast(err.message, "error");
    } finally {
      state.busy = false;
      state.busyAction = null;
      updateControls();
    }
  }

  function togglePassword() {
    const showing = els.password.type === "text";
    els.password.type = showing ? "password" : "text";
    els.togglePass.textContent = showing ? "显示" : "隐藏";
    els.togglePass.setAttribute("aria-label", showing ? "显示密码" : "隐藏密码");
  }

  function generatePassword() {
    const alphabet = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";
    const values = new Uint32Array(16);
    if (window.crypto && window.crypto.getRandomValues) {
      window.crypto.getRandomValues(values);
    } else {
      for (let i = 0; i < values.length; i += 1) {
        values[i] = Math.floor(Math.random() * 0xffffffff);
      }
    }
    let password = "";
    for (let i = 0; i < values.length; i += 1) {
      password += alphabet[values[i] % alphabet.length];
    }
    els.password.value = password;
    els.password.type = "text";
    els.togglePass.textContent = "隐藏";
    els.togglePass.setAttribute("aria-label", "隐藏密码");
    toast("已生成新的随机密码", "ok");
    els.password.focus();
    els.password.select();
  }

  /* Events -------------------------------------------------------------- */

  els.primaryBtn.addEventListener("click", () => {
    if (state.active) {
      stopHotspot();
    } else {
      startHotspot();
    }
  });

  els.saveBtn.addEventListener("click", saveConfig);
  els.togglePass.addEventListener("click", togglePassword);
  els.generatePass.addEventListener("click", generatePassword);
  els.refreshBtn.addEventListener("click", () => refresh(true));

  els.bandSeg.addEventListener("click", (event) => {
    const button = event.target.closest(".seg-btn");
    if (!button || button.disabled || state.busy) return;
    state.band = button.dataset.band === "a" ? "a" : "bg";
    updateBandUI(true);
  });

  els.iface.addEventListener("change", () => {
    if (state.band === "a" && !fiveGSupported()) {
      state.band = "bg";
    }
    updateBandUI(false);
  });

  els.openQrBtn.addEventListener("click", openQrSheet);
  els.closeQrBtn.addEventListener("click", closeQrSheet);
  els.qrBackdrop.addEventListener("click", closeQrSheet);

  els.toggleQrPass.addEventListener("click", () => {
    state.qrPassVisible = !state.qrPassVisible;
    updateQrSheet();
  });

  els.copySsidBtn.addEventListener("click", () => copyText(currentSsid(), "网络名称"));
  els.copyPassBtn.addEventListener("click", () => copyText(currentPassword(), "密码"));

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeQrSheet();
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !state.busy) {
      refresh(false);
    }
  });

  window.setInterval(() => {
    if (!document.hidden && !state.busy) {
      refresh(false);
    }
  }, 5000);

  refresh(true);
})();