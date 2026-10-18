// Dedicated loopback-only component tests; source feeds and deployed apps are unused.
module.exports = function(config) {
  config.set({
    frameworks: ['jasmine','@angular-devkit/build-angular'],
    plugins: [require('karma-jasmine'),require('karma-chrome-launcher'),require('@angular-devkit/build-angular/plugins/karma')],
    browsers: ['ChromeHeadlessWorkspace'],
    customLaunchers: {ChromeHeadlessWorkspace:{base:'ChromeHeadless',flags:['--no-sandbox','--disable-dev-shm-usage','--disable-gpu']}},
    hostname: '127.0.0.1', listenAddress: '127.0.0.1', port: 9876,
    browserNoActivityTimeout: 60000, captureTimeout: 60000,
    singleRun: true, reporters: ['progress'],
    client: {jasmine:{random:false}},
  });
};
