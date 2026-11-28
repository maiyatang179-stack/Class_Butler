(() => {
  const frame = document.getElementById('demo-frame');
  const stage = document.getElementById('demo-stage');
  const roleSelect = document.getElementById('role-select');
  const motionToggle = document.getElementById('motion-toggle');
  const status = document.getElementById('demo-status');
  const desktopButton = document.getElementById('desktop-mode');
  const mobileButton = document.getElementById('mobile-mode');
  const replayButton = document.getElementById('replay-motion');

  function postToPage(type, value) {
    if (frame.contentWindow) {
      frame.contentWindow.postMessage({ type, enabled: value }, location.origin);
    }
  }

  function setDevice(mode) {
    stage.dataset.device = mode;
    const desktop = mode === 'desktop';
    desktopButton.setAttribute('aria-pressed', String(desktop));
    mobileButton.setAttribute('aria-pressed', String(!desktop));
  }

  async function switchRole(role) {
    roleSelect.disabled = true;
    status.textContent = '正在切换隔离演示角色…';
    try {
      const response = await fetch('/__demo__/switch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ role })
      });
      const result = await response.json();
      if (!response.ok || !result.ok) {
        throw new Error(result.message || '角色切换失败');
      }
      frame.src = initialNavigation && requestedTarget ? requestedTarget : result.target;
      initialNavigation = false;
      status.textContent = '正在载入实时页面…';
    } catch (error) {
      status.textContent = error.message || '无法连接隔离实例';
    } finally {
      roleSelect.disabled = false;
    }
  }

  roleSelect.addEventListener('change', () => switchRole(roleSelect.value));
  desktopButton.addEventListener('click', () => setDevice('desktop'));
  mobileButton.addEventListener('click', () => setDevice('mobile'));
  motionToggle.addEventListener('change', () => postToPage('liquid-glass-motion', motionToggle.checked));
  replayButton.addEventListener('click', () => postToPage('liquid-glass-replay', true));
  frame.addEventListener('load', () => {
    postToPage('liquid-glass-motion', motionToggle.checked);
    try {
      const title = frame.contentDocument.title;
      status.textContent = title ? `实时页面 · ${title}` : '实时页面已载入';
    } catch {
      status.textContent = '实时页面已载入';
    }
  });

  const params = new URLSearchParams(location.search);
  const requestedPath = params.get('target');
  const requestedTarget = requestedPath && /^\/(?!\/)/.test(requestedPath) ? requestedPath : '';
  let initialNavigation = true;
  const requestedRole = params.get('role');
  if (['teacher', 'monitor', 'student', 'admin'].includes(requestedRole)) {
    roleSelect.value = requestedRole;
  }
  const requestedDevice = params.get('device');
  const defaultDevice = matchMedia('(max-width: 700px)').matches ? 'mobile' : 'desktop';
  setDevice(['desktop', 'mobile'].includes(requestedDevice) ? requestedDevice : defaultDevice);
  switchRole(roleSelect.value);
})();