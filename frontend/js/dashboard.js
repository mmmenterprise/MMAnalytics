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

// Last year can be compared for the sales measures only.
const LAST_YEAR_METRICS = ['sold_qty', 'sold_p', 'margin'];
function updateLastYearOption() {
  const box = document.getElementById('include-last-year');
  const ok = LAST_YEAR_METRICS.includes(document.getElementById('chart-metric').value);
  box.disabled = !ok;
  box.parentElement.title = ok ? '' : 'Last year is available for Sold Qty, Sold P$ and Margin';
  box.parentElement.style.opacity = ok ? '' : '0.5';
}
updateLastYearOption();
document.getElementById('chart-metric').addEventListener('change', () => { updateLastYearOption(); loadChart(); });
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

const GMROI_TIP = 'Gross margin over the last 12 months ÷ current inventory at cost';
const ITEM_VIEWS = {
  performance: {
    note: '',
    columns: [
      ['Item', i => i.description || i.sid], ['UPC/ALU', i => i.upc_alu], ['Store', i => i.store_name],
      ['Sold Qty', i => i.sold_qty], ['Sold P$', i => i.sold_p], ['Turn', i => i.turn],
      ['GMROI (12 mo)', i => i.gmroi, GMROI_TIP], ['Stock/Sales', i => i.stock_sales],
      ['Sell Thru', i => i.sell_thru], ['Stockout', i => i.stockout], ['Excess', i => i.excess],
    ],
    empty: 'No items for this period',
  },
  stockout: {
    note: 'Items that sold in this period with less on hand than one day of average sales. Fastest sellers first.',
    columns: [
      ['Item', i => i.description || i.sid], ['UPC/ALU', i => i.upc_alu], ['Store', i => i.store_name],
      ['Cost', i => i.cost], ['On Hand', i => i.on_hand],
    ],
    empty: 'No stockout risks for this period',
  },
  excess: {
    note: 'Items with more than 90 days of average sales on hand, including stock that did not sell in this period. Most money tied up first.',
    columns: [
      ['Item', i => i.description || i.sid], ['UPC/ALU', i => i.upc_alu], ['Store', i => i.store_name],
      ['Cost', i => i.cost], ['On Hand', i => i.on_hand],
    ],
    empty: 'No excess inventory for this period',
  },
};

function escapeHtml(v) {
  return String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
}

document.getElementById('item-view').addEventListener('change', loadItems);
document.querySelectorAll('.card-link').forEach(card => card.addEventListener('click', () => {
  document.getElementById('item-view').value = card.dataset.view;
  loadItems();
  document.getElementById('items-section').scrollIntoView({ behavior: 'smooth' });
}));

async function loadItems() {
  const period = document.getElementById('period-select').value || '7d';
  const store = document.getElementById('store-select').value || 'all';
  const viewName = document.getElementById('item-view').value || 'performance';
  const view = ITEM_VIEWS[viewName];
  const thead = document.querySelector('#items-table thead tr');
  const tbody = document.querySelector('#items-table tbody');
  const cols = view.columns.length;
  thead.innerHTML = view.columns.map(([name, , tip]) =>
    `<th${tip ? ` title="${escapeHtml(tip)}"` : ''}>${escapeHtml(name)}</th>`).join('');
  tbody.innerHTML = `<tr><td colspan="${cols}" class="empty">Loading…</td></tr>`;
  const note = document.getElementById('item-view-note');
  note.textContent = view.note;
  try {
    const res = await fetch(`${API_BASE}/dashboard/items?period=${period}&store=${store}&view=${viewName}`, {
      headers: { 'Authorization': `Bearer ${token}` }
    });
    if (!res.ok) throw new Error('Failed to load items');
    const items = await res.json();
    if (document.getElementById('item-view').value !== viewName) return;  // view changed meanwhile

    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="${cols}" class="empty">${view.empty}</td></tr>`;
      return;
    }
    if (viewName !== 'performance' && items.length >= 500) {
      note.textContent = view.note + ' Showing the first 500.';
    }
    tbody.innerHTML = items.map(item =>
      '<tr>' + view.columns.map(([, value]) => `<td>${escapeHtml(value(item))}</td>`).join('') + '</tr>'
    ).join('');
    filterItems();
  } catch (err) {
    console.error(err);
    tbody.innerHTML = `<tr><td colspan="${cols}" class="empty">Unable to load items</td></tr>`;
  }
}

let salesChart = null;

async function loadChart() {
  const period = document.getElementById('period-select').value || '30d';
  const metric = document.getElementById('chart-metric').value || 'sold_p';
  const store = document.getElementById('store-select').value || 'all';
  const lyBox = document.getElementById('include-last-year');
  const includeLastYear = lyBox.checked && !lyBox.disabled;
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
  const padL = 60, padR = 20, padT = 34, padB = 40;
  const points = data.current || [];
  if (!points.length) {
    ctx.fillStyle = '#94a3b8';
    ctx.font = '14px sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText('No data for this period', w / 2, h / 2);
    return;
  }

  const lastYear = data.last_year || [];
  const values = points.map(p => p.value || 0).concat(lastYear.map(p => p.value || 0));
  const maxVal = Math.max(...values, 1);
  const money = metric === 'sold_p' || metric === 'margin';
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
    const label = money ? '$' + val.toFixed(0) : val.toFixed(1);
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

  // Last year: dashed grey line on the same days, with a legend
  if (lastYear.length) {
    const ly = lastYear;
    ctx.strokeStyle = '#94a3b8';
    ctx.lineWidth = 2;
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ly.forEach((p, i) => {
      const x = padL + i * stepX;
      const y = padT + plotH - ((p.value || 0) / maxVal) * plotH;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.stroke();
    ctx.setLineDash([]);

    const lyTotal = ly.reduce((t, p) => t + (p.value || 0), 0);
    const curTotal = points.reduce((t, p) => t + (p.value || 0), 0);
    const fmt = v => money ? '$' + v.toLocaleString(undefined, {maximumFractionDigits: 0})
                           : v.toLocaleString(undefined, {maximumFractionDigits: 1});
    ctx.font = '12px sans-serif';
    ctx.textAlign = 'left';
    let lx = padL + 8;
    [['#3b82f6', [], `This year: ${fmt(curTotal)}`],
     ['#94a3b8', [4, 4], `Last year: ${fmt(lyTotal)}`]].forEach(([color, dash, text]) => {
      ctx.strokeStyle = color;
      ctx.setLineDash(dash);
      ctx.beginPath(); ctx.moveTo(lx, padT - 6); ctx.lineTo(lx + 22, padT - 6); ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = '#475569';
      ctx.fillText(text, lx + 28, padT - 2);
      lx += 28 + ctx.measureText(text).width + 24;
    });
  }
}

loadStores();
loadDashboard();
loadItems();
loadChart();
