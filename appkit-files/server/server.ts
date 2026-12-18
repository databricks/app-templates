import { createApp, files, server } from '@databricks/appkit';
import { withinVolume } from './files-policy';
import { protectServer } from './security';

createApp({
  plugins: [
    files({
      volumes: {
        // auth: 'on-behalf-of-user' runs every list, read, upload and delete with the
        // signed-in user's token, so Unity Catalog checks that user's volume grants.
        // Without it, the volume runs as the app's service principal.
        // publicRead() is AppKit's default policy, which denies upload, mkdir and delete;
        // use files.policy.all(withinVolume, files.policy.allowAll()) to enable them.
        files: {
          auth: 'on-behalf-of-user',
          policy: files.policy.all(withinVolume, files.policy.publicRead()),
        },
      },
    }),
    server(),
  ],
  onPluginsReady(appkit) {
    appkit.server.extend((app) => {
      app.disable('x-powered-by');
    });
  },
})
  .then((appkit) => protectServer(appkit.server.getServer()))
  .catch(console.error);
