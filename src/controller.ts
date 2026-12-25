// Who is responsible for the data processing (GDPR Art. 13, Swiss FADP Art. 19).
// Both values appear in the privacy policy. A production build stops while one is missing.
export const controller = {
  // Name, optionally followed by the postal address, one entry per line.
  address: ['Daniel Abegglen'],
  email: 'datenschutz@open-bridge.io',
};

if (import.meta.env.PROD && (controller.address.length === 0 || !controller.email)) {
  throw new Error('src/controller.ts: the privacy policy needs the name and e-mail of the person responsible.');
}
