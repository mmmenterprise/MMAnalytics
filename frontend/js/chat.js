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
// Bumped by Clear, so an answer still on its way to a cleared conversation is dropped.
let conversationId = 0;

const backdrop = document.getElementById('chat-backdrop');

function openChat() {
  panel.classList.remove('hidden');
  backdrop.classList.remove('hidden');
  input.focus();
}

function closeChat() {
  panel.classList.add('hidden');
  backdrop.classList.add('hidden');
}

function clearChat() {
  conversationId++;
  chatHistory.length = 0;
  messages.innerHTML = '';
  input.value = '';
  sendBtn.disabled = false;
  input.focus();
}

toggle.addEventListener('click', openChat);
document.getElementById('clear-chat').addEventListener('click', clearChat);
closeBtn.addEventListener('click', closeChat);
backdrop.addEventListener('click', closeChat);
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && !panel.classList.contains('hidden')) closeChat();
});

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  const question = input.value.trim();
  if (!question || sendBtn.disabled) return;

  addMessage(question, 'user');
  input.value = '';
  sendBtn.disabled = true;
  const thinking = addMessage('Thinking…', 'ai', true);
  const myConversation = conversationId;

  try {
    const res = await fetch(`${API_BASE}/ask`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${token}`
      },
      body: JSON.stringify({ question, history: chatHistory })
    });

    if (myConversation !== conversationId) return;  // cleared while waiting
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
    if (myConversation !== conversationId) return;
    thinking.remove();
    addMessage(`Sorry, something went wrong (${err.message}). Please try again.`, 'ai');
  } finally {
    if (myConversation === conversationId) {
      sendBtn.disabled = false;
      input.focus();
    }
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
