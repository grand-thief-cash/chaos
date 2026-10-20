// Cthulhu owns the UI; development and production use the same API prefix.
module.exports = {
  '/leto-runtime': {
    target: 'http://127.0.0.1:8088',
    changeOrigin: true,
    pathRewrite: {'^/leto-runtime': ''}
  }
};
