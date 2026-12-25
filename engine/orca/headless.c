/*
 * What Orca's CLI needs from the desktop web view when there is none. CLI::run() asks at start-up whether WebKitGTK
 * can use shared memory instead of DMABUF, before it looks at the command line, and only to choose WEBKIT_*
 * environment variables for the desktop windows. The engine has no WebKitGTK to ask: answer as the official build does
 * with Ubuntu 24.04's (2.44 or newer). Every other web view function stays a trap.
 */
#include <stdbool.h>

/* static bool WebView::SupportsForceSharedMemory() (src/slic3r/GUI/Widgets/WebView.cpp) */
bool _ZN7WebView25SupportsForceSharedMemoryEv(void) { return true; }
