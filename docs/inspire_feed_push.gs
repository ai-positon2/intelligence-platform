/**
 * Inspire Leads Data Dump: sends the platform the counted columns, once a day, and nothing else.
 *
 * It runs inside Google as the sheet's owner and POSTs to the platform, so the sheet is not shared with anyone and no web app has to be opened
 * to the internet. Only the columns listed in INSPIRE_WANTED are ever sent: no name, phone, email, transcript or contact column. The same list
 * (WANTED in tracker/inspire_liine.py) is applied again on the platform, so a column added here by mistake is dropped there.
 *
 * Install (once, as the sheet's owner):
 *   1. Open the Data Dump > Extensions > Apps Script (a project opened from the sheet is bound to it; a standalone project also works, it opens the
 *      sheet by its id). If the project already has code (a daily refresh, for example) leave it alone: add a NEW
 *      file (+ next to Files > Script), name it InspireFeed, paste this in and save. Every name here starts with "inspire" or INSPIRE, so it cannot
 *      clash with the existing code.
 *   2. Project Settings (gear) > Script properties > Add script property:  KEY = a long random string (30+ characters).
 *      On the platform server set INSPIRE_FEED_KEY to the same string.
 *   3. Pick the function inspireInstallTrigger in the toolbar and press Run. Authorize when asked (it reads the sheet and calls the platform).
 *      That creates the daily trigger (about 07:00 sheet time). Then pick inspirePush and Run once to send today's numbers now.
 *      The run log shows the platform's answer.
 * After a change to this file nothing needs deploying: the trigger runs the saved code.
 */
var INSPIRE_SHEET_ID = '1mYWR_j3qrRDXBG8QSrJEdEBy_3Sx5p9eGZDPpOQHWmI';   // used when this project is not bound to the sheet
var INSPIRE_FEED_URL = 'https://intelligence.position2.com/p2/paid-marketing/api/inspire-feed';

var INSPIRE_WANTED = {
  liine: ['sources', 'source', 'date1', 'date', 'calldate', 'createddate', 'initialmarketingchannel', 'initialtouchmarketingchannel',
          'lasttouchmarketingchannel', 'lastmarketingchannel', 'marketingchannel', 'channel', 'interactiontype', 'interaction',
          'category', 'type', 'calltype', 'count', 'initialdivision', 'lasttouchdivision'],
  crm: ['sources', 'source', 'date', 'type', 'leadtype', 'count'],
  lsa: ['date1', 'leadreceived', 'count', 'accountname', 'leadstatus'],
  lsaspend: ['date', 'account', 'accountname', 'campaignname', 'impressions', 'clicks', 'cost']
};

function inspireNorm_(h) { return String(h === null || h === undefined ? '' : h).toLowerCase().replace(/[^a-z0-9]/g, ''); }

function inspireKind_(title) {
  var t = String(title).trim().toLowerCase();
  if (/^crm\b/.test(t)) return 'crm';
  var lsa = /^lsa\b/.test(t) || t.indexOf('local services') >= 0;
  if (lsa && /spend|traffic|cost/.test(t)) return 'lsaspend';
  if (lsa) return 'lsa';
  return 'liine';
}

/** The tabs, each cut to the columns the platform counts. */
function inspireTabs_() {
  var ss = SpreadsheetApp.getActiveSpreadsheet() || SpreadsheetApp.openById(INSPIRE_SHEET_ID);
  var tz = ss.getSpreadsheetTimeZone();
  var tabs = [];
  ss.getSheets().forEach(function (sh) {
    var title = sh.getName(), k = inspireKind_(title);
    if (k === 'liine' && !/^liine\b/i.test(title.trim())) return;          // only the Liine, CRM and LSA tabs
    var last = sh.getLastRow(), cols = sh.getLastColumn();
    if (last < 1 || cols < 1) return;
    var head = sh.getRange(1, 1, 1, cols).getValues()[0], pick = [], seen = {};
    head.forEach(function (h, i) { var n = inspireNorm_(h); if (INSPIRE_WANTED[k].indexOf(n) >= 0 && !seen[n]) { seen[n] = 1; pick.push(i); } });
    if (!pick.length) return;
    var rows = [pick.map(function (i) { return head[i]; })];
    if (last > 1) {
      sh.getRange(2, 1, last - 1, cols).getValues().forEach(function (r) {       // only the picked columns are copied out
        rows.push(pick.map(function (i) {
          var v = r[i];
          return (v instanceof Date) ? Utilities.formatDate(v, tz, 'yyyy-MM-dd') : v;
        }));
      });
    }
    tabs.push({title: title, rows: rows});
  });
  return tabs;
}

/** Sends the counted columns to the platform. Run by the daily trigger; run it once by hand to send now. */
function inspirePush() {
  var key = PropertiesService.getScriptProperties().getProperty('KEY');
  if (!key) throw new Error('Add the script property KEY first (Project Settings > Script properties).');
  var res = UrlFetchApp.fetch(INSPIRE_FEED_URL, {
    method: 'post', contentType: 'application/json', headers: {'X-Inspire-Key': key},
    payload: JSON.stringify({tabs: inspireTabs_()}), muteHttpExceptions: true
  });
  Logger.log('Platform answered %s: %s', res.getResponseCode(), res.getContentText().slice(0, 300));
  if (res.getResponseCode() !== 200) throw new Error('The platform refused the push (' + res.getResponseCode() + '). Check KEY and INSPIRE_FEED_KEY match.');
}

/** Run once: makes inspirePush run every day. */
function inspireInstallTrigger() {
  ScriptApp.getProjectTriggers().forEach(function (t) { if (t.getHandlerFunction() === 'inspirePush') ScriptApp.deleteTrigger(t); });
  ScriptApp.newTrigger('inspirePush').timeBased().everyDays(1).atHour(7).create();
}
