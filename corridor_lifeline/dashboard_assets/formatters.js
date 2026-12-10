'use strict';
(() => {
  const aud = new Intl.NumberFormat('en-AU', {
    style: 'currency', currency: 'AUD', minimumFractionDigits: 2, maximumFractionDigits: 2,
  });
  // Presentation only; authoritative cent accounting remains on the backend.
  const money = value => Number.isFinite(value) ? aud.format(value === 0 ? 0 : value) : 'Unknown';
  const formatters = Object.freeze({money});
  if (typeof window !== 'undefined') window.AtlasIQFormat = formatters;
  if (typeof module !== 'undefined' && module.exports) module.exports = formatters;
})();
