// Brand tokens (REACH + TIFA). Change colours/fonts here and run build.sh to re-skin the whole MIS.
module.exports = {
  content: ['../web/**/*.html', '../web/assets/*.js'],
  theme: {
    extend: {
      colors: {
        brand: { 50: '#EEF3FC', 100: '#DCE6F8', 200: '#B7CBF0', 500: '#2A5BC0', DEFAULT: '#1A47A0', 600: '#1A47A0', 700: '#153A84', 800: '#102D68' },
        tifa: { 50: '#EEF4F4', 100: '#D5E4E5', 200: '#AFC9CB', 500: '#3D6C70', DEFAULT: '#2C5457', 600: '#2C5457', 700: '#234345', 800: '#1A3335', 900: '#122426' },
        accent: { 50: '#FEF3EA', 100: '#FDE3CD', DEFAULT: '#F47B20', 600: '#DD6A12', 700: '#B95810' },
        info: { 50: '#E7F6FD', DEFAULT: '#0A9FE0', 700: '#0779AB' },
        sun: { 50: '#FFF9E0', DEFAULT: '#FDC713', 700: '#8A6A00' },
      },
      // No web font is downloaded: the page uses Noto Sans when the device has it, else the system font.
      fontFamily: { sans: ['"Noto Sans"', 'ui-sans-serif', 'system-ui', '-apple-system', '"Segoe UI"', 'Roboto', 'sans-serif'] },
    },
  },
};
