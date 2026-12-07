const API_BASE = 'https://api.mmanalyticsnow.com';
const token = localStorage.getItem('mma_token');
if (!token) window.location.href = 'index.html';

document.getElementById('change-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const form = e.target;
  const errorEl = document.getElementById('error-message');
  const doneEl = document.getElementById('done-message');
  const button = form.querySelector('button');
  const current = document.getElementById('current').value;
  const password = document.getElementById('password').value;
  const confirm = document.getElementById('confirm').value;
  errorEl.hidden = true;

  if (password !== confirm) {
    errorEl.textContent = 'The new passwords do not match.';
    errorEl.hidden = false;
    return;
  }

  button.disabled = true;
  try {
    const res = await fetch(`${API_BASE}/password/change`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` },
      body: JSON.stringify({ current_password: current, new_password: password })
    });
    if (res.status === 401) {
      localStorage.removeItem('mma_token');
      window.location.href = 'index.html';
      return;
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || 'Could not change your password.');
    form.hidden = true;
    doneEl.textContent = 'Your password has been changed.';
    doneEl.hidden = false;
  } catch (err) {
    errorEl.textContent = err.message;
    errorEl.hidden = false;
    button.disabled = false;
  }
});
