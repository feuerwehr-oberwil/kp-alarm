// Android's back button, one way out per press: an open layer or screen, then the page's history, and only
// then Android puts the app away.
import { App } from '@capacitor/app'
import { Capacitor } from '@capacitor/core'

if (Capacitor.getPlatform() === 'android') {
  void App.addListener('backButton', ({ canGoBack }) => {
    if (!window.dispatchEvent(new Event('native-back', { cancelable: true }))) return
    if (canGoBack) window.history.back()
    else void App.minimizeApp()
  })
}
