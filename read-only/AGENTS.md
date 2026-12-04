# Working on the GoGoVan app

Use this directory as the source for changes to the restored dashboard, collector and Mac proxy. Commit working changes and verify the pushed GitHub branch before reporting a release. Keep deployment-specific addresses, portal IDs, credentials, live readings and local configuration files outside Git. Recheck both the direct Pi route and the private HTTPS route, including a query string, after deployment.

Keep the GX collector read-only. Coach controls use the owner’s private dashboard and fresh hardware state. The awning requires verified Park and reliable motor-stop feedback. Use simulated equipment for write-path tests.
