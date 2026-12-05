// API_BASE and token already declared in dashboard.js

const panel = document.getElementById('chat-panel');
const toggle = document.getElementById('ask-ai-toggle');
const closeBtn = document.getElementById('close-chat');
const form = document.getElementById('chat-form');
const input = document.getElementById('chat-input');
const messages = document.getElementById('chat-messages');
const sendBtn = form.querySelector('button[type="submit"]');

// Earlier questions and answers, sent with each request so follow-ups work.
const chatHistory = [];

toggle.addEventListener('click', () => {
  panel.classList.remove('hidden');
  input.focus();
});

closeBtn.addEventListener('click', () => {
  panel.classList.add('hidden');
});

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  const question = input.value.trim();
  if (!question || sendBtn.disabled) return;

  addMessage(question, 'user');
  input.value = '';
  sendBtn.disabled = true;
  const thinking = addMessage('Thinking…', 'ai', true);

  try {
    const res = await fetch(`${API_BASE}/ask`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${token}`
      },
      body: JSON.stringify({ question, history: chatHistory })
    });

    thinking.remove();

    if (res.status === 401) {
      addMessage('Your session has expired. Please log in again.', 'ai');
      return;
    }
    if (!res.ok) {
      let detail = '';
      try { detail = (await res.json()).detail || ''; } catch (_) {}
      throw new Error(`Server error ${res.status}${detail ? ': ' + detail : ''}`);
    }

    const data = await res.json();
    const answer = data.answer || 'No response';
    addMessage(answer, 'ai');
    chatHistory.push({ role: 'user', content: question }, { role: 'assistant', content: answer });
  } catch (err) {
    thinking.remove();
    addMessage(`Sorry, something went wrong (${err.message}). Please try again.`, 'ai');
  } finally {
    sendBtn.disabled = false;
    input.focus();
  }
});

function addMessage(text, role, isThinking = false) {
  const div = document.createElement('div');
  div.className = `message ${role}${isThinking ? ' thinking' : ''}`;
  div.textContent = text;
  messages.appendChild(div);
  messages.scrollTop = messages.scrollHeight;
  return div;
}
