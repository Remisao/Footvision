import i18n from 'i18next'
import { initReactI18next } from 'react-i18next'
import fr from './fr.json'
import en from './en.json'

const savedLang = typeof window !== 'undefined' ? window.localStorage.getItem('calibre_lang') : null

i18n.use(initReactI18next).init({
  resources: {
    fr: { translation: fr },
    en: { translation: en },
  },
  lng: savedLang === 'en' ? 'en' : 'fr', // Français par défaut
  fallbackLng: 'fr',
  interpolation: {
    escapeValue: false,
  },
})

export default i18n
