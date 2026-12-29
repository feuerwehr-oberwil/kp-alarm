// The start in a browser. The phone apps start at native/main.
const [, first] = location.pathname.split('/')

if (import.meta.env.DEV && new URLSearchParams(location.search).has('phone')) (await import('./crew/standIn')).installCrewPhone()
if (first === 'admin') void (await import('./admin/start')).startAdmin()
else if (first === 'datenschutz') void (await import('./privacy/start')).startPrivacy()
else void (await import('./crewStart')).startCrew()
