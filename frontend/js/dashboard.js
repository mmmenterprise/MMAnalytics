const API_BASE = 'https://api.mmanalyticsnow.com';
const token = localStorage.getItem('mma_token');

if (!token) {
  window.location.href = 'login.html';
}

document.getElementById('user-email').textContent = localStorage.getItem('mma_email') || '';

document.getElementById('logout-btn').addEventListener('click', () => {
  localStorage.removeItem('mma_token');
  localStorage.removeItem('mma_email');
  window.location.href = 'login.html';
});

async function loadDashboard() {
  const period = document.getElementById('period-select').value || '7d';
  try {
    const res = await fetch(`${API_BASE}/dashboard/summary?period=${period}`, {
      headers: { 'Authorization': `Bearer ${token}` }
    });
    if (!res.ok) throw new Error('Failed to load summary');
    const data = await res.json();

    document.getElementById('sold-qty').textContent = data.sold_qty ?? '—';
    document.getElementById('sold-p').textContent = data.sold_p ?? '—';
    document.getElementById('turn').textContent = data.turn ?? '—';
    document.getElementById('gmroi').textContent = data.gmroi ?? '—';
    document.getElementById('stock-sales').textContent = data.stock_sales ?? '—';
    document.getElementById('sell-thru').textContent = data.sell_thru ?? '—';
    document.getElementById('stockout-risks').textContent = data.stockout_risks ?? '—';
    document.getElementById('excess-inventory').textContent = data.excess_inventory ?? '—';
  } catch (err) {
    console.error(err);
  }
}

document.getElementById('period-select').addEventListener('change', () => {
  loadDashboard();
  loadItems();
});

async function loadItems() {
  const period = document.getElementById('period-select').value || '7d';
  const tbody = document.querySelector('#items-table tbody');
  try {
    const res = await fetch(`${API_BASE}/dashboard/items?period=${period}`, {
      headers: { 'Authorization': `Bearer ${token}` }
    });
    if (!res.ok) throw new Error('Failed to load items');
    const items = await res.json();

    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="10" class="empty">No items for this period</td></tr>';
      return;
    }

    tbody.innerHTML = items.map(item => `
      <tr>
        <td>${item.description || item.sid}</td>
        <td>${item.store_name || ''}</td>
        <td>${item.sold_qty}</td>
        <td>${item.sold_p}</td>
        <td>${item.turn}</td>
        <td>${item.gmroi}</td>
        <td>${item.stock_sales}</td>
        <td>${item.sell_thru}</td>
        <td>${item.stockout}</td>
        <td>${item.excess}</td>
      </tr>
    `).join('');
  } catch (err) {
    tbody.innerHTML = '<tr><td colspan="10" class="empty">Unable to load items</td></tr>';
  }
}

loadDashboard();
loadItems();
