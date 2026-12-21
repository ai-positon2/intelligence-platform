/**
 * Inspire Leads Data Dump: hands the platform the counted columns, nothing else.
 *
 * Install (once, as the sheet's owner):
 *   1. Open the Data Dump > Extensions > Apps Script. Paste this file over Code.gs and save.
 *   2. Project Settings (gear) > Script properties > Add script property:  KEY = a long random string (30+ characters). Keep it.
 *   3. Deploy > New deployment > type Web app:  Execute as = Me,  Who has access = Anyone.  Authorize when asked. Copy the Web app URL.
 *   4. On the platform server set INSPIRE_SHEET_SCRIPT_URL = that URL and INSPIRE_SHEET_SCRIPT_KEY = the same KEY.
 * After a change to this file: Deploy > Manage deployments > edit > New version (the URL stays the same).
 *
 * "Anyone" only means the address needs no Google sign-in; without the KEY it answers {"error":"forbidden"}.
 * Only the columns listed in WANTED are ever sent: no name, phone, email, transcript or contact column.
 * The same list is applied again on the platform (tracker/inspire_liine.py), so a column added here by mistake is dropped there.
 */
var WANTED = {
  liine: ['sources', 'source', 'date1', 'date', 'calldate', 'createddate', 'initialmarketingchannel', 'initialtouchmarketingchannel',
          'lasttouchmarketingchannel', 'lastmarketingchannel', 'marketingchannel', 'channel', 'interactiontype', 'interaction',
          'category', 'type', 'calltype', 'count', 'initialdivision', 'lasttouchdivision'],
  crm: ['sources', 'source', 'date', 'type', 'leadtype', 'count'],
  lsa: ['date1', 'leadreceived', 'count', 'accountname'],
  lsaspend: ['date', 'account', 'accountname', 'campaignname', 'impressions', 'clicks', 'cost']
};

function norm_(h) { return String(h === null || h === undefined ? '' : h).toLowerCase().replace(/[^a-z0-9]/g, ''); }

function kind_(title) {
  var t = String(title).trim().toLowerCase();
  if (/^crm\b/.test(t)) return 'crm';
  var lsa = /^lsa\b/.test(t) || t.indexOf('local services') >= 0;
  if (lsa && /spend|traffic|cost/.test(t)) return 'lsaspend';
  if (lsa) return 'lsa';
  return 'liine';
}

function out_(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }

function doGet(e) {
  var key = PropertiesService.getScriptProperties().getProperty('KEY');
  if (!key || !e || !e.parameter || e.parameter.key !== key) return out_({error: 'forbidden'});
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var tz = ss.getSpreadsheetTimeZone();
  var tabs = [];
  ss.getSheets().forEach(function (sh) {
    var title = sh.getName(), k = kind_(title);
    if (k === 'liine' && !/^liine\b/i.test(title.trim())) return;          // only the Liine, CRM and LSA tabs
    var last = sh.getLastRow(), cols = sh.getLastColumn();
    if (last < 1 || cols < 1) return;
    var head = sh.getRange(1, 1, 1, cols).getValues()[0], pick = [], seen = {};
    head.forEach(function (h, i) { var n = norm_(h); if (WANTED[k].indexOf(n) >= 0 && !seen[n]) { seen[n] = 1; pick.push(i); } });
    if (!pick.length) return;
    var rows = [pick.map(function (i) { return head[i]; })];
    var data = sh.getRange(2, 1, Math.max(last - 1, 1), cols).getValues();      // the picked columns are cut out below, the rest is never returned
    if (last > 1) data.forEach(function (r) {
      rows.push(pick.map(function (i) {
        var v = r[i];
        return (v instanceof Date) ? Utilities.formatDate(v, tz, 'yyyy-MM-dd') : v;
      }));
    });
    tabs.push({title: title, rows: rows});
  });
  return out_({tabs: tabs});
}
