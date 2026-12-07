const API_BASE = 'https://api.mmanalyticsnow.com';
const resetToken = new URLSearchParams(window.location.search).get('token');
const errorEl = document.getElementById('error-message');

if (!resetToken) {
  errorEl.textContent = 'This link is incomplete. Please request a new one.';
  errorEl.hidden = false;
  document.querySelector('#set-form button').disabled = true;
}

document.getElementById('set-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const password = document.getElementById('password').value;
  const confirm = document.getElementById('confirm').value;
  const button = e.target.querySelector('button');
  errorEl.hidden = true;

  if (password !== confirm) {
    errorEl.textContent = 'The passwords do not match.';
    errorEl.hidden = false;
    return;
  }

  button.disabled = true;
  try {
    const res = await fetch(`${API_BASE}/password/set`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: resetToken, password })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || 'Could not set your password.');
    localStorage.setItem('mma_token', data.token);
    localStorage.setItem('mma_email', data.email || '');
    window.location.href = 'dashboard.html';
  } catch (err) {
    errorEl.textContent = err.message;
    errorEl.hidden = false;
    button.disabled = false;
  }
});
