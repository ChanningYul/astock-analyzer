import './style.css';
import { initDataSourcesPage, teardownDataSourcesPage } from './data-sources.js';
import { initResearchFeedPage, teardownResearchFeedPage } from './research-feed.js';
import { initStocksPage, teardownStocksPage } from './stocks.js';

let currentPage = '';

function getRoute() {
  const hash = window.location.hash || '#/';
  if (hash.startsWith('#/data')) return 'data';
  if (hash.startsWith('#/stocks')) return 'stocks';
  return 'feed';
}

async function navigate() {
  const nextPage = getRoute();
  if (nextPage === currentPage) return;

  if (currentPage === 'stocks') teardownStocksPage();
  if (currentPage === 'data') teardownDataSourcesPage();
  if (currentPage === 'feed') teardownResearchFeedPage();

  currentPage = nextPage;

  if (nextPage === 'data') {
    await initDataSourcesPage();
    return;
  }
  if (nextPage === 'stocks') {
    await initStocksPage();
    return;
  }
  await initResearchFeedPage();
}

window.addEventListener('hashchange', () => {
  navigate().catch(console.error);
});

navigate().catch(console.error);
