const API_BASE = 'https://api.mmanalyticsnow.com';

document.getElementById('request-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const form = e.target;
  const errorEl = document.getElementById('error-message');
  const doneEl = document.getElementById('done-message');
  const button = form.querySelector('button');
  errorEl.hidden = true;
  button.disabled = true;

  try {
    const res = await fetch(`${API_BASE}/password/request`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: document.getElementById('email').value.trim() })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || 'Something went wrong. Please try again.');
    form.hidden = true;
    doneEl.textContent = (data.message || 'Check your email for a link.') +
      " If it doesn't arrive in a few minutes, check your spam folder.";
    doneEl.hidden = false;
  } catch (err) {
    errorEl.textContent = err.message;
    errorEl.hidden = false;
    button.disabled = false;
  }
});
