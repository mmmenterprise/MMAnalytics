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
  loadChart();
});

loadDashboard();
loadItems();
loadChart();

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

let salesChart = null;

async function loadChart() {
  const period = document.getElementById('period-select').value || '30d';
  const includeLastYear = document.getElementById('include-last-year').checked;
  try {
    const res = await fetch(`${API_BASE}/dashboard/sales-chart?period=${period}&include_last_year=${includeLastYear}`, {
      headers: { 'Authorization': `Bearer ${token}` }
    });
    if (!res.ok) return;
    const data = await res.json();

    const ctx = document.getElementById('sales-chart').getContext('2d');
    if (salesChart) salesChart.destroy();

    const datasets = [{
      label: 'This Year',
      data: data.current.map(d => d.amount),
      borderColor: '#3b82f6',
      tension: 0.2,
      fill: false
    }];

    if (data.last_year) {
      datasets.push({
        label: 'Last Year',
        data: data.last_year.map(d => d.amount),
        borderColor: '#94a3b8',
        borderDash: [5, 5],
        tension: 0.2,
        fill: false
      });
    }

    salesChart = new Chart(ctx, {
      type: 'line',
      data: {
        labels: data.current.map(d => d.date.slice(5)),
        datasets
      },
      options: {
        responsive: true,
        plugins: { legend: { display: datasets.length > 1 } },
        scales: { y: { beginAtZero: true } }
      }
    });
  } catch (err) {
    console.error(err);
  }
}

document.getElementById('include-last-year').addEventListener('change', loadChart);

document.getElementById('item-filter').addEventListener('input', () => {
  const filter = document.getElementById('item-filter').value.toLowerCase();
  document.querySelectorAll('#items-table tbody tr').forEach(row => {
    const text = row.textContent.toLowerCase();
    row.style.display = text.includes(filter) ? '' : 'none';
  });
});
