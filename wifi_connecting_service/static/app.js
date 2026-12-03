/*jshint esversion: 8 */
// Captive-portal client: load networks, refresh, connect.
(function () {
  'use strict';

  const form = document.getElementById('wifiForm');
  const select = document.getElementById('networkSelect');
  const refreshBtn = document.getElementById('refreshBtn');
  const pwdInput = document.getElementById('password');
  const eyeToggle = document.getElementById('eyeToggle');
  const eyeIcon = eyeToggle.querySelector('.icon-eye');
  const eyeOffIcon = eyeToggle.querySelector('.icon-eye-off');
  const connectBtn = document.getElementById('connectBtn');
  const errorMsg = document.getElementById('errorMsg');
  const errorText = document.getElementById('errorText');
  const successPanel = document.getElementById('successPanel');

  // ---- password visibility toggle ----
  eyeToggle.addEventListener('click', () => {
    const showing = pwdInput.type === 'text';
    pwdInput.type = showing ? 'password' : 'text';
    eyeIcon.classList.toggle('icon-hidden', !showing);
    eyeOffIcon.classList.toggle('icon-hidden', showing);
    eyeToggle.setAttribute('aria-label', showing ? 'Показати пароль' : 'Сховати пароль');
  });

  // ---- clear the error as soon as the user edits the password ----
  pwdInput.addEventListener('input', clearError);

  function clearError() {
    errorMsg.classList.remove('visible');
    pwdInput.classList.remove('input-error');
  }

  function showError(message) {
    errorText.textContent = message;
    errorMsg.classList.add('visible');
    pwdInput.classList.add('input-error');
  }

  // ---- populate the network <select> ----
  function populateNetworks(networks) {
    const previous = select.value;
    select.innerHTML = '';
    if (!networks.length) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.disabled = true;
      opt.selected = true;
      opt.textContent = 'Мережі не знайдено';
      select.appendChild(opt);
      return;
    }
    networks.forEach((net) => {
      const opt = document.createElement('option');
      opt.value = net.ssid;
      opt.textContent = net.ssid;
      select.appendChild(opt);
    });
    // keep the previous choice if it is still visible
    if (previous && networks.some((n) => n.ssid === previous)) {
      select.value = previous;
    }
  }

  async function loadNetworks() {
    refreshBtn.classList.add('spinning');
    refreshBtn.disabled = true;
    try {
      const resp = await fetch('/api/networks', { cache: 'no-store' });
      const data = await resp.json();
      populateNetworks(data.networks || []);
    } catch (err) {
      populateNetworks([]);
    } finally {
      refreshBtn.classList.remove('spinning');
      refreshBtn.disabled = false;
    }
  }

  refreshBtn.addEventListener('click', () => {
    if (refreshBtn.classList.contains('spinning')){
      return;
    }
    void loadNetworks();
  });

  // ---- connect ----
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (connectBtn.classList.contains('loading')){
      return;
    }
    if (!select.value) {
      showError('Оберіть мережу Wi-Fi.');
      return;
    }

    connectBtn.classList.add('loading');
    connectBtn.disabled = true;
    clearError();

    try {
      const resp = await fetch('/api/connect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ssid: select.value, password: pwdInput.value }),
      });
      const data = await resp.json();
      if (data.success) {
        form.style.display = 'none';
        successPanel.classList.add('visible');
        return; // hotspot/server will go down shortly
      }
      showError(data.error || 'Не вдалося під’єднатися. Спробуйте ще раз.');
    } catch (err) {
      showError('Не вдалося під’єднатися. Спробуйте ще раз.');
    } finally {
      if (!successPanel.classList.contains('visible')) {
        connectBtn.classList.remove('loading');
        connectBtn.disabled = false;
      }
    }
  });

  // ---- initial load ----
  void loadNetworks();
})();
