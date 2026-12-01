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
  const days = document.getElementById('period-select').value || 7;
  try {
    const res = await fetch(`${API_BASE}/dashboard/summary?days=${days}`, {
      headers: { 'Authorization': `Bearer ${token}` }
    });
    if (!res.ok) throw new Error('Failed to load summary');
    const data = await res.json();

    document.getElementById('total-sales').textContent = data.total_sales ?? '—';
    document.getElementById('units-sold').textContent = data.units_sold ?? '—';
    document.getElementById('stockout-risks').textContent = data.stockout_risks ?? '—';
    document.getElementById('excess-inventory').textContent = data.excess_inventory ?? '—';
    document.getElementById('sales-label').textContent = `Total Sales (Last ${days} Days)`;
  } catch (err) {
    console.error(err);
  }
}

document.getElementById('period-select').addEventListener('change', loadDashboard);

document.getElementById('review-items-btn').addEventListener('click', () => {
  document.getElementById('recommendations-table').scrollIntoView({ behavior: 'smooth' });
});

async function loadRecommendations() {
  const tbody = document.querySelector('#recommendations-table tbody');
  try {
    const res = await fetch(`${API_BASE}/dashboard/recommendations`, {
      headers: { 'Authorization': `Bearer ${token}` }
    });
    if (!res.ok) throw new Error('Failed to load recommendations');
    const items = await res.json();

    if (!items.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="empty">No recommendations at this time</td></tr>';
      return;
    }

    tbody.innerHTML = items.map((item, idx) => `
      <tr>
        <td>${item.description || item.sid}</td>
        <td>${item.store_name || item.storesid}</td>
        <td>${item.on_hand}</td>
        <td>${item.on_order ?? 0}</td>
        <td><button class="btn-secondary btn-sm details-btn" data-idx="${idx}">Details</button></td>
      </tr>
    `).join('');

    // Store items for details lookup
    window._recItems = items;

    tbody.querySelectorAll('.details-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        const item = window._recItems[btn.dataset.idx];
        alert(
          `Item: ${item.description || item.sid}\n` +
          `SID: ${item.sid}\n` +
          `Store: ${item.store_name || item.storesid}\n` +
          `On Hand: ${item.on_hand}\n` +
          `On Order: ${item.on_order ?? 0}`
        );
      });
    });
  } catch (err) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty">Unable to load recommendations</td></tr>';
  }
}

loadDashboard();
loadRecommendations();
