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
  const store = document.getElementById('store-select').value || 'all';
  try {
    const res = await fetch(`${API_BASE}/dashboard/summary?period=${period}&store=${store}`, {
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

async function loadStores() {
  try {
    const res = await fetch(`${API_BASE}/dashboard/stores`, {
      headers: { 'Authorization': `Bearer ${token}` }
    });
    if (!res.ok) return;
    const stores = await res.json();
    const sel = document.getElementById('store-select');
    stores.forEach(s => {
      const opt = document.createElement('option');
      opt.value = s.storesid;
      opt.textContent = s.storecode || s.storename;
      sel.appendChild(opt);
    });
  } catch (err) {
    console.error(err);
  }
}

document.getElementById('store-select').addEventListener('change', () => {
  loadDashboard();
  loadItems();
  loadChart();
});

document.getElementById('period-select').addEventListener('change', () => {
  loadDashboard();
  loadItems();
  loadChart();
});

document.getElementById('chart-metric').addEventListener('change', loadChart);
document.getElementById('include-last-year').addEventListener('change', loadChart);

document.getElementById('item-filter').addEventListener('input', filterItems);

function filterItems() {
  const filter = (document.getElementById('item-filter').value || '').toLowerCase();
  const rows = document.querySelectorAll('#items-table tbody tr');
  rows.forEach(row => {
    if (row.querySelector('.empty')) return;
    const text = row.textContent.toLowerCase();
    row.style.display = text.includes(filter) ? '' : 'none';
  });
}

async function loadItems() {
  const period = document.getElementById('period-select').value || '7d';
  const store = document.getElementById('store-select').value || 'all';
  const tbody = document.querySelector('#items-table tbody');
  try {
    const res = await fetch(`${API_BASE}/dashboard/items?period=${period}&store=${store}`, {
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
    filterItems();
  } catch (err) {
    console.error(err);
    tbody.innerHTML = '<tr><td colspan="10" class="empty">Unable to load items</td></tr>';
  }
}

let salesChart = null;

async function loadChart() {
  const period = document.getElementById('period-select').value || '30d';
  const store = document.getElementById('store-select').value || 'all';
  const includeLastYear = document.getElementById('include-last-year').checked;
  const canvas = document.getElementById('sales-chart');
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  try {
    const res = await fetch(`${API_BASE}/dashboard/sales-chart?period=${period}&include_last_year=${includeLastYear}&store=${store}`, {
      headers: { 'Authorization': `Bearer ${token}` }
    });
    if (!res.ok) {
      ctx.fillStyle = '#94a3b8';
      ctx.font = '14px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('Sales chart unavailable', canvas.width / 2, canvas.height / 2);
      return;
    }
    const data = await res.json();
    drawSimpleChart(ctx, canvas, data);
  } catch (err) {
    console.error(err);
    ctx.fillStyle = '#94a3b8';
    ctx.font = '14px sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText('Unable to load chart', canvas.width / 2, canvas.height / 2);
  }
}

function drawSimpleChart(ctx, canvas, data) {
  const w = canvas.width;
  const h = canvas.height;
  const pad = 40;
  const points = data.current || [];
  if (!points.length) {
    ctx.fillStyle = '#94a3b8';
    ctx.font = '14px sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText('No sales data for this period', w / 2, h / 2);
    return;
  }

  const amounts = points.map(p => p.amount);
  const maxAmt = Math.max(...amounts, 1);
  const stepX = (w - pad * 2) / Math.max(points.length - 1, 1);

  // Grid line
  ctx.strokeStyle = '#e2e8f0';
  ctx.beginPath();
  ctx.moveTo(pad, h - pad);
  ctx.lineTo(w - pad, h - pad);
  ctx.stroke();

  // This year line
  ctx.strokeStyle = '#3b82f6';
  ctx.lineWidth = 2;
  ctx.beginPath();
  points.forEach((p, i) => {
    const x = pad + i * stepX;
    const y = h - pad - (p.amount / maxAmt) * (h - pad * 2);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  // Last year if present
  if (data.last_year && data.last_year.length) {
    const ly = data.last_year;
    const lyStep = (w - pad * 2) / Math.max(ly.length - 1, 1);
    ctx.strokeStyle = '#94a3b8';
    ctx.setLineDash([5, 5]);
    ctx.beginPath();
    ly.forEach((p, i) => {
      const x = pad + i * lyStep;
      const y = h - pad - (p.amount / maxAmt) * (h - pad * 2);
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.setLineDash([]);
  }
}

loadDashboard();
loadItems();
loadChart();
