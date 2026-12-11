const API_BASE = 'https://api.mmanalyticsnow.com';
const token = localStorage.getItem('mma_token');

if (!token) {
  window.location.href = 'index.html';
}

// If the session has ended (expired, signed out elsewhere, password changed),
// any API call returns 401: send the user back to sign in.
const _fetch = window.fetch.bind(window);
window.fetch = async (...args) => {
  const res = await _fetch(...args);
  if (res.status === 401) {
    localStorage.removeItem('mma_token');
    window.location.href = 'index.html';
  }
  return res;
};

document.getElementById('user-email').textContent = localStorage.getItem('mma_email') || '';

document.getElementById('logout-btn').addEventListener('click', async () => {
  try {
    await _fetch(`${API_BASE}/logout`, { method: 'POST', headers: { 'Authorization': `Bearer ${token}` } });
  } catch (_) { /* sign out locally anyway */ }
  localStorage.removeItem('mma_token');
  localStorage.removeItem('mma_email');
  window.location.href = 'index.html';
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
  const metric = document.getElementById('chart-metric').value || 'sold_p';
  const store = document.getElementById('store-select').value || 'all';
  const includeLastYear = document.getElementById('include-last-year').checked;
  const canvas = document.getElementById('sales-chart');
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  // Update title
  const titles = {
    sold_qty: 'Sold Qty',
    sold_p: 'Sold P$',
    margin: 'Margin',
    turn: 'Turn',
    stock_sales: 'Stock/Sales',
    sell_thru: 'Sell Thru'
  };
  document.getElementById('chart-title').textContent = titles[metric] || 'Sales';

  try {
    const res = await fetch(`${API_BASE}/dashboard/sales-chart?period=${period}&metric=${metric}&include_last_year=${includeLastYear}&store=${store}`, {
      headers: { 'Authorization': `Bearer ${token}` }
    });
    if (!res.ok) {
      ctx.fillStyle = '#94a3b8';
      ctx.font = '14px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('Chart unavailable', canvas.width / 2, canvas.height / 2);
      return;
    }
    const data = await res.json();
    if (data.error) {
      ctx.fillStyle = '#ef4444';
      ctx.font = '12px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('Error: ' + data.error, canvas.width / 2, canvas.height / 2);
      console.error('Chart error:', data.error);
      return;
    }
    drawChart(ctx, canvas, data, metric);
  } catch (err) {
    console.error(err);
  }
}

function drawChart(ctx, canvas, data, metric) {
  // Size canvas to container
  const container = canvas.parentElement;
  canvas.width = container.clientWidth - 40;
  canvas.height = 200;

  const w = canvas.width;
  const h = canvas.height;
  const padL = 60, padR = 20, padT = 20, padB = 40;
  const points = data.current || [];
  if (!points.length) {
    ctx.fillStyle = '#94a3b8';
    ctx.font = '14px sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText('No data for this period', w / 2, h / 2);
    return;
  }

  const values = points.map(p => p.value || 0);
  const maxVal = Math.max(...values, 1);
  const plotW = w - padL - padR;
  const plotH = h - padT - padB;
  const stepX = plotW / Math.max(points.length - 1, 1);

  // Y axis labels and grid
  ctx.fillStyle = '#64748b';
  ctx.font = '11px sans-serif';
  ctx.textAlign = 'right';
  for (let i = 0; i <= 4; i++) {
    const val = (maxVal / 4) * i;
    const y = padT + plotH - (val / maxVal) * plotH;
    const label = metric === 'sold_p' ? '$' + val.toFixed(0) : val.toFixed(1);
    ctx.fillText(label, padL - 8, y + 4);
    ctx.strokeStyle = '#e2e8f0';
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(w - padR, y);
    ctx.stroke();
  }

  // X axis labels
  ctx.textAlign = 'center';
  ctx.fillStyle = '#64748b';
  const labelIndices = [0, Math.floor(points.length / 2), points.length - 1];
  labelIndices.forEach(i => {
    if (points[i]) {
      const x = padL + i * stepX;
      ctx.fillText(points[i].date.slice(5), x, h - 10);
    }
  });

  // Line
  ctx.strokeStyle = '#3b82f6';
  ctx.lineWidth = 2;
  ctx.beginPath();
  points.forEach((p, i) => {
    const x = padL + i * stepX;
    const y = padT + plotH - ((p.value || 0) / maxVal) * plotH;
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  // Dots for non-zero points (makes sparse data visible)
  ctx.fillStyle = '#3b82f6';
  points.forEach((p, i) => {
    if (p.value > 0) {
      const x = padL + i * stepX;
      const y = padT + plotH - (p.value / maxVal) * plotH;
      ctx.beginPath();
      ctx.arc(x, y, 4, 0, Math.PI * 2);
      ctx.fill();
    }
  });

  // Last year
  if (data.last_year && data.last_year.length) {
    const ly = data.last_year;
    const lyStep = plotW / Math.max(ly.length - 1, 1);
    ctx.strokeStyle = '#94a3b8';
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ly.forEach((p, i) => {
      const x = padL + i * lyStep;
      const y = padT + plotH - ((p.value || 0) / maxVal) * plotH;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.setLineDash([]);
  }
}

loadStores();
loadDashboard();
loadItems();
loadChart();
