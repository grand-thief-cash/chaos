// Cthulhu owns the UI; development and production use the same API prefix.
module.exports = {
  '/hermes-api': {
    target: 'http://127.0.0.1:8090',
    changeOrigin: true,
    pathRewrite: {'^/hermes-api': ''}
  },
  '/leto-runtime': {
    target: 'http://127.0.0.1:8088',
    changeOrigin: true,
    pathRewrite: {'^/leto-runtime': ''}
  }
};
