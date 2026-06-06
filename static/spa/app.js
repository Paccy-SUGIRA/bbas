const loginForm = document.getElementById('login-form');
const usernameInput = document.getElementById('username');
const passwordInput = document.getElementById('password');
const tokenInput = document.getElementById('token-input');
const useTokenBtn = document.getElementById('use-token');
const loginResult = document.getElementById('login-result');
const dashboardSection = document.getElementById('dashboard-section');
const loginSection = document.getElementById('login-section');
const roleHeading = document.getElementById('role-heading');
const dashboardContent = document.getElementById('dashboard-content');
const adminSection = document.getElementById('admin-section');
const logoutBtn = document.getElementById('logout');
const startScanBtn = document.getElementById('start-scan');
const stopScanBtn = document.getElementById('stop-scan');
const qrReaderDiv = document.getElementById('qr-reader');
const scannedTokenEl = document.getElementById('scanned-token');
const submitAttendanceBtn = document.getElementById('submit-attendance');
const deviceFingerprintEl = document.getElementById('device-fingerprint');
const attendanceResultEl = document.getElementById('attendance-result');
const manualFallbackDiv = document.getElementById('manual-fallback');
const manualTokenInput = document.getElementById('manual-token');
const pasteTokenBtn = document.getElementById('paste-token-btn');
const courseNameInput = document.getElementById('course-name');
const courseCodeInput = document.getElementById('course-code');
const courseDescriptionInput = document.getElementById('course-description');
const courseLecturerSelect = document.getElementById('course-lecturer');
const createCourseBtn = document.getElementById('create-course');
const courseResultEl = document.getElementById('course-result');
const sessionCourseSelect = document.getElementById('session-course');
const sessionDurationInput = document.getElementById('session-duration');
const sessionLatInput = document.getElementById('session-lat');
const sessionLngInput = document.getElementById('session-lng');
const sessionRadiusInput = document.getElementById('session-radius');
const startSessionAdminBtn = document.getElementById('start-session-admin');
const sessionResultEl = document.getElementById('session-result');
const sessionQrHolder = document.getElementById('session-qr-holder');

let html5QrScanner = null;
let adminDashboardData = null;

function setToken(t){
  localStorage.setItem('bbas_token', t);
}
function getToken(){
  return localStorage.getItem('bbas_token');
}
function clearToken(){
  localStorage.removeItem('bbas_token');
}

async function fetchDashboard(){
  const token = getToken();
  if(!token) return;
  const res = await fetch('/accounts/dashboard/api/', {headers: {'Authorization': 'Bearer '+token}});
  if(!res.ok){
    loginResult.innerText = 'Failed to fetch dashboard: '+res.status;
    return;
  }
  const data = await res.json();
  renderDashboard(data);
  // auto behaviors after rendering
  try{
    // lecturer: if active session exists, ensure QR is visible
    if(data.courses !== undefined && data.active_session){
      // scroll to dashboard content to make QR visible
      document.querySelector('#dashboard-content img.qr')?.scrollIntoView({behavior:'smooth'});
    }
    // student: if there are active sessions, auto-start camera scan to capture QR
    if(data.active_sessions && data.active_sessions.length>0){
      // auto-start scan for convenience (user may need to allow camera)
      setTimeout(()=>{ startScan(); }, 250);
    }
  }catch(e){ console.warn('auto dashboard behaviors failed', e); }
}

function renderDashboard(data){
  loginSection.classList.add('hidden');
  dashboardSection.classList.remove('hidden');
  adminSection?.classList.add('hidden');
  if(data.users !== undefined){
    roleHeading.innerText = 'Admin Dashboard (API)';
    adminDashboardData = data;
    const lecturers = (data.lecturers || []).map(l=>`${l.username}${l.first_name || l.last_name ? ' ('+[l.first_name,l.last_name].filter(Boolean).join(' ')+')' : ''}`);
    const recent = (data.recent_sessions || []).map(s=>`<li>${s.course__name} by ${s.lecturer__username} - active: ${s.is_active}</li>`).join('');
    const courses = (data.course_list || []).map(c=>`<li>${c.code} - ${c.name} (${c.lecturer__username})</li>`).join('');
    dashboardContent.innerHTML = `<p>Users: ${data.users}</p><p>Courses: ${data.courses}</p><p>Sessions: ${data.sessions || 0}</p><p class="muted">Admin creates courses and sessions here; lecturers only see QR.</p><h3>Lecturers</h3><ul>${lecturers.map(v=>`<li>${v}</li>`).join('') || '<li>No lecturers found</li>'}</ul><h3>Courses</h3><ul>${courses || '<li>No courses yet</li>'}</ul><h3>Recent Sessions</h3><ul>${recent || '<li>No sessions yet</li>'}</ul>`;
    if(adminSection) adminSection.classList.remove('hidden');
    renderAdminSelectors(data);
    return;
  }
  if(data.courses !== undefined){
    roleHeading.innerText = 'Lecturer Dashboard (API)';
    const lecturerName = data.lecturer ? (data.lecturer.full_name || data.lecturer.username) : 'Lecturer';
    let html = `<h3>${lecturerName} — Your courses</h3><ul>` + data.courses.map(c=>`<li>${c.code} - ${c.name} <small class="muted">(${c.id})</small></li>`).join('') + '</ul>';
    if(data.active_session){
      const sess = data.active_session;
      const tokenRaw = sess.qr_token;
      const token = encodeURIComponent(tokenRaw || '');
      html += `<h3>Active session</h3><p>Session ID: ${sess.id}</p>`;
      html += `<p>Started: ${sess.started_at || 'N/A'} — Expires: ${sess.expires_at || 'N/A'}</p>`;
      html += `<div><img class="qr" id="lecturer-qr-img" src="https://chart.googleapis.com/chart?chs=300x300&cht=qr&chl=${token}" alt="qr" /></div>`;
      html += `<div style="margin-top:8px"><button id="copy-token">Copy token</button> <button id="download-qr">Download QR</button> <button id="close-session">Close session</button> <button id="view-attendance">View Attendance</button></div>`;
      // enrolled students
      const enrolled = sess.enrolled_students || [];
      html += `<h4>Enrolled students (${enrolled.length})</h4><ul>` + enrolled.map(s=>`<li>${s.username} ${s.first_name||s.last_name?`(${[s.first_name,s.last_name].filter(Boolean).join(' ')})`:''}</li>`).join('') + '</ul>';
      // attendance so far
      const attendance = sess.attendance || [];
      html += `<h4>Attendance submitted (${attendance.length})</h4><ul>` + attendance.map(a=>`<li>${a.student_username} — ${a.submitted_at} — ${a.is_verified? 'Verified':'Pending'}</li>`).join('') + '</ul>';
      html += `<div id="attendance-list" style="margin-top:12px"></div>`;
    }
    dashboardContent.innerHTML = html;
    return;
  }

  // Lecturer UI helpers
  async function copyTokenToClipboard(token){
    try{ await navigator.clipboard.writeText(token); alert('Token copied'); }catch(e){ alert('Copy failed: '+e); }
  }

  async function downloadQrImageForToken(token){
    try{
      const url = `https://chart.googleapis.com/chart?chs=600x600&cht=qr&chl=${encodeURIComponent(token)}`;
      const r = await fetch(url);
      const blob = await r.blob();
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `session_qr.png`;
      document.body.appendChild(a);
      a.click();
      a.remove();
    }catch(e){ alert('Download failed: '+e); }
  }

  async function closeSessionRequest(sessionId){
    const token = getToken();
    if(!token) return alert('Not authenticated');
    const res = await fetch(`/api/attendance/close/${sessionId}/`, { method: 'POST', headers: { 'Authorization':'Bearer '+token } });
    if(res.ok){ alert('Session closed'); await fetchDashboard(); } else { alert('Close failed: '+res.status); }
  }

  async function fetchSessionAttendance(sessionId){
    const token = getToken();
    if(!token) return alert('Not authenticated');
    const res = await fetch(`/api/attendance/session/${sessionId}/attendance/`, { headers: { 'Authorization':'Bearer '+token } });
    if(!res.ok) return alert('Failed to load attendance: '+res.status);
    const j = await res.json();
    const listDiv = document.getElementById('attendance-list');
    const rows = (j.attendance||[]).map(a=>`<tr><td>${a.student}</td><td>${a.submitted_at}</td><td>${a.blockchain_hash}</td><td>${a.blockchain_status||''}</td><td>${a.tx_hash||''}</td></tr>`).join('');
    listDiv.innerHTML = `<h4>Attendance (${(j.attendance||[]).length})</h4><table style="width:100%;border-collapse:collapse"><thead><tr><th>Student</th><th>Submitted</th><th>Hash</th><th>Status</th><th>Tx</th></tr></thead><tbody>${rows}</tbody></table>`;
  }

  // Event delegation for lecturer buttons after render
  document.addEventListener('click', (e)=>{
    if(e.target && e.target.id === 'copy-token'){
      const img = document.getElementById('lecturer-qr-img');
      const src = img?.src || '';
      // extract token from src query param 'chl'
      try{ const params = new URL(src).searchParams; const t = params.get('chl'); copyTokenToClipboard(decodeURIComponent(t)); }catch(e){ alert('Copy failed'); }
    }
    if(e.target && e.target.id === 'download-qr'){
      const img = document.getElementById('lecturer-qr-img');
      const src = img?.src || ''; try{ const params = new URL(src).searchParams; const t = params.get('chl'); downloadQrImageForToken(decodeURIComponent(t)); }catch(e){ alert('Download failed'); }
    }
    if(e.target && e.target.id === 'close-session'){
      const sessionEl = dashboardContent.querySelector('p');
      const text = sessionEl ? sessionEl.innerText : '';
      const match = text.match(/[0-9a-fA-F\-]{36}/);
      if(match){ closeSessionRequest(match[0]); } else { alert('Session id not found'); }
    }
    if(e.target && e.target.id === 'view-attendance'){
      const sessionEl = dashboardContent.querySelector('p');
      const text = sessionEl ? sessionEl.innerText : '';
      const match = text.match(/[0-9a-fA-F\-]{36}/);
      if(match){ fetchSessionAttendance(match[0]); } else { alert('Session id not found'); }
    }
  });
  // student
  roleHeading.innerText = 'Student Dashboard (API)';
  let html = '<h3>Enrolled</h3><ul>' + data.enrolled.map(c=>`<li>${c.code} - ${c.name}</li>`).join('') + '</ul>';
  html += '<h3>Recent Attendance</h3><ul>' + data.recent_attendance.map(a=>`<li>${a.session_id} - ${a.blockchain_hash} - Verified: ${a.is_verified}</li>`).join('') + '</ul>';
  dashboardContent.innerHTML = html;
}

function renderAdminSelectors(data){
  const lecturers = data.lecturers || [];
  const courses = data.course_list || [];
  if(courseLecturerSelect){
    courseLecturerSelect.innerHTML = lecturers.map(l=>`<option value="${l.id}">${l.username}</option>`).join('') || '<option value="">No lecturers available</option>';
  }
  if(sessionCourseSelect){
    sessionCourseSelect.innerHTML = courses.map(c=>`<option value="${c.id}">${c.code} - ${c.name}</option>`).join('') || '<option value="">No courses available</option>';
  }
}

async function createCourse(){
  const token = getToken();
  if(!token){ courseResultEl.innerText = 'Log in first.'; return; }
  const payload = {
    name: courseNameInput.value.trim(),
    code: courseCodeInput.value.trim(),
    description: courseDescriptionInput.value.trim(),
    lecturer_id: courseLecturerSelect.value,
  };
  courseResultEl.innerText = 'Creating course...';
  const res = await fetch('/api/attendance/courses/create/', {
    method: 'POST',
    headers: { 'Content-Type':'application/json', 'Authorization':'Bearer '+token },
    body: JSON.stringify(payload),
  });
  const body = await res.json().catch(()=>({}));
  if(res.ok){
    courseResultEl.innerText = body.detail || 'Course created';
    await fetchDashboard();
  }else{
    courseResultEl.innerText = body.detail || JSON.stringify(body);
  }
}

async function createSession(){
  const token = getToken();
  if(!token){ sessionResultEl.innerText = 'Log in first.'; return; }
  const payload = {
    course_id: sessionCourseSelect.value,
    duration_minutes: Number(sessionDurationInput.value || 15),
    location_lat: Number(sessionLatInput.value),
    location_lng: Number(sessionLngInput.value),
    location_radius_metres: Number(sessionRadiusInput.value || 100),
  };
  sessionResultEl.innerText = 'Starting session...';
  sessionQrHolder.innerHTML = '';
  const res = await fetch('/api/attendance/start/', {
    method: 'POST',
    headers: { 'Content-Type':'application/json', 'Authorization':'Bearer '+token },
    body: JSON.stringify(payload),
  });
  const body = await res.json().catch(()=>({}));
  if(res.ok){
    sessionResultEl.innerText = `${body.detail || 'Session started'} | Expires: ${body.expires_at}`;
    if(body.qr_code){
      sessionQrHolder.innerHTML = `<p>QR token ready:</p><img class="qr" src="data:image/png;base64,${body.qr_code}" alt="session qr" />`;
    }
    await fetchDashboard();
  }else{
    sessionResultEl.innerText = body.detail || JSON.stringify(body);
  }
}

loginForm.addEventListener('submit', async (e)=>{
  e.preventDefault();
  const username = usernameInput.value.trim();
  const password = passwordInput.value.trim();
  loginResult.innerText = 'Logging in...';
  const res = await fetch('/api/auth/login/', {
    method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({username, password})
  });
  if(!res.ok){ loginResult.innerText = 'Login failed: '+res.status; return; }
  const j = await res.json();
  const token = j.access;
  setToken(token);
  loginResult.innerText = 'Login successful';
  await fetchDashboard();
});

useTokenBtn.addEventListener('click', ()=>{
  const t = tokenInput.value.trim();
  if(t){ setToken(t); loginResult.innerText='Token set'; fetchDashboard(); }
});

logoutBtn.addEventListener('click', ()=>{ clearToken(); dashboardSection.classList.add('hidden'); loginSection.classList.remove('hidden'); loginResult.innerText='Logged out'; });

createCourseBtn?.addEventListener('click', createCourse);
startSessionAdminBtn?.addEventListener('click', createSession);

// Auto-fetch if token present
if(getToken()){ fetchDashboard(); }

// Device fingerprint (simple heuristic)
function computeFingerprint(){
  try{
    const ua = navigator.userAgent || '';
    const s = window.screen || {};
    return `${ua}|${s.width||0}|${s.height||0}|${s.colorDepth||0}|${Intl.DateTimeFormat().resolvedOptions().timeZone||''}`;
  }catch(e){ return navigator.userAgent || 'unknown'; }
}

deviceFingerprintEl.innerText = computeFingerprint();

// QR scanning (uses html5-qrcode library if available)
async function startScan(){
  scannedTokenEl.innerText = '';
  attendanceResultEl.innerText = '';
  // Load html5-qrcode dynamically if it's not already present
  if(!window.Html5Qrcode){
    const src = 'https://unpkg.com/html5-qrcode@2.3.7/minified/html5-qrcode.min.js';
    await new Promise((resolve, reject)=>{
      const s = document.createElement('script');
      s.src = src;
      s.onload = resolve;
      s.onerror = ()=>reject(new Error('Failed to load QR script'));
      document.head.appendChild(s);
    }).catch(err=>{
      attendanceResultEl.innerText = 'Failed to load QR library: '+err;
      // show manual fallback input so user can paste token
      if(manualFallbackDiv) manualFallbackDiv.style.display = 'block';
    });
  }
  if(window.Html5Qrcode){
    html5QrScanner = new Html5Qrcode('qr-reader');
    startScanBtn.classList.add('hidden');
    stopScanBtn.classList.remove('hidden');
    try{
      await html5QrScanner.start({ facingMode: 'environment' }, { fps:10, qrbox:250 }, (decoded) => {
        scannedTokenEl.innerText = decoded;
        // auto-stop after decode
        stopScan();
      }, (err)=>{
        // ignore decode errors
      });
    }catch(e){ attendanceResultEl.innerText = 'Camera error: '+e; stopScan(); }
  }else{
    attendanceResultEl.innerText = 'QR library not available.';
    if(manualFallbackDiv) manualFallbackDiv.style.display = 'block';
  }
}

function stopScan(){
  if(html5QrScanner){
    html5QrScanner.stop().then(()=>{ html5QrScanner.clear(); html5QrScanner = null; }).catch(()=>{});
  }
  startScanBtn.classList.remove('hidden');
  stopScanBtn.classList.add('hidden');
}

startScanBtn?.addEventListener('click', startScan);
stopScanBtn?.addEventListener('click', stopScan);

async function submitAttendance(){
  const token = getToken();
  if(!token){ attendanceResultEl.innerText = 'No access token. Log in first.'; return; }
  const qr_token = scannedTokenEl.innerText || prompt('Enter QR token:');
  if(!qr_token){ attendanceResultEl.innerText = 'No QR token provided'; return; }
  attendanceResultEl.innerText = 'Submitting...';
  // get geolocation
  function sendWithCoords(lat,lng){
    const payload = { qr_token, location_lat: lat, location_lng: lng, device_fingerprint: computeFingerprint() };
    fetch('/api/attendance/submit/', { method:'POST', headers:{ 'Content-Type':'application/json', 'Authorization':'Bearer '+token }, body: JSON.stringify(payload) })
      .then(r=>r.json().then(j=>({ok:r.ok, status:r.status, body:j}))).then(res=>{
        if(res.ok){
          attendanceResultEl.innerText = 'Success: '+JSON.stringify(res.body);
          if(res.body && res.body.attendance_id){
            pollAnchoringStatus(res.body.attendance_id).catch(e=>{ console.warn('poll error', e); });
          }
        } else {
          attendanceResultEl.innerText = 'Failed ('+res.status+'): '+JSON.stringify(res.body);
        }
      }).catch(e=>{ attendanceResultEl.innerText = 'Request error: '+e; });
  }
  if(navigator.geolocation){
    navigator.geolocation.getCurrentPosition((p)=> sendWithCoords(p.coords.latitude, p.coords.longitude), (err)=>{ sendWithCoords(null,null); });
  }else{ sendWithCoords(null,null); }
}

submitAttendanceBtn?.addEventListener('click', submitAttendance);

pasteTokenBtn?.addEventListener('click', ()=>{
  const t = manualTokenInput.value.trim();
  if(t){ scannedTokenEl.innerText = t; attendanceResultEl.innerText = 'Token set from manual input'; }
});

async function pollAnchoringStatus(attendanceId){
  const token = getToken();
  if(!token) return;
  let tries = 0;
  while(tries < 15){
    const res = await fetch(`/api/attendance/status/${attendanceId}/`, { headers: { 'Authorization': 'Bearer '+token } });
    if(!res.ok){ attendanceResultEl.innerText = 'Status check failed: '+res.status; return; }
    const j = await res.json().catch(()=>({}));
    attendanceResultEl.innerText = 'Anchoring: '+(j.status || 'UNKNOWN') + (j.tx_hash ? (' tx: '+j.tx_hash) : '');
    if(j.status && j.status !== 'PENDING') return;
    await new Promise(r=>setTimeout(r, 3000));
    tries++;
  }
  attendanceResultEl.innerText += ' (anchoring timed out)';
}
