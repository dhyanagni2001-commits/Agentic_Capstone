"""Real ATS widgets, offline: a local page with vanilla-JS imitations of what Greenhouse job boards use
(react-select style comboboxes, a compact selected display, a multi-select, an async autocomplete, a file input
hidden behind an "Attach" button that is replaced by a filename chip, starred labels, numeric and bracketed ids).

Found on real postings (Discord, Reddit, GitLab, Cloudflare; dry runs on 2026-12-06), then pinned down here so the
behaviour does not depend on a live site.
"""

from pathlib import Path

import pytest

from applyguard.browser.session import PlaywrightDriver

PAGE = r"""<!doctype html><html><head><style>.visually-hidden{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}</style></head>
<body><h1>Data Engineer</h1><form action="http://ats.local/jobs/1">
<label for="first_name">First Name<span aria-hidden="true">*</span></label><input id="first_name" type="text">

<label id="country-label" for="country">Country*</label>
<div class="w" data-opts='[["United States +1","+1"],["Canada +1","+1"],["Afghanistan +93","+93"]]'><div class="select__control"><div class="vc"><div class="ph">Select...</div>
<input id="country" role="combobox" aria-required="true" aria-labelledby="country-label" aria-expanded="false" value=""></div></div></div>
<input required value="" tabindex="-1" style="opacity:0;height:0">

<label id="4033064002-label" for="4033064002">Gender*</label>
<div class="w" data-opts='[["Male"],["Female"],["I don&#39;t wish to answer"]]'><div class="select__control"><div class="vc">
<input id="4033064002" role="combobox" aria-required="true" aria-expanded="false" value=""></div></div></div>

<label for="race">Race or Ethnicity (optional)</label>
<div class="w" data-multi="1" data-opts='[["East Asian"],["White"],["I don&#39;t wish to answer"]]'><div class="select__control"><div class="vc">
<input id="race" role="combobox" aria-expanded="false" value=""></div></div></div>

<label for="candidate-location">Location (City)*</label>
<div class="w" data-async="1"><div class="select__control"><div class="vc">
<input id="candidate-location" role="combobox" aria-expanded="false" value=""></div></div></div>

<div id="upload-label-resume" class="label">Resume/CV*</div>
<div class="button-container"><div><button type="button">Attach</button><label class="visually-hidden" for="resume">Attach</label>
<input id="resume" class="visually-hidden" type="file"></div></div>

<label for="question_68338707[]_738777769"><input type="checkbox" id="question_68338707[]_738777769"> Acknowledge/Confirm*</label>
<input type="submit" value="Submit application"></form>
<script>
const PLACES = ["Los Angeles, California, United States", "Los Alamos, New Mexico, United States"];
for (const w of document.querySelectorAll('.w')) {
  const input = w.querySelector('input'); const vc = w.querySelector('.vc');
  const lb = 'react-select-' + input.id + '-listbox';
  input.setAttribute('aria-controls', lb);
  const close = () => { const el = document.getElementById(lb); if (el) el.remove(); input.setAttribute('aria-expanded', 'false'); };
  const choose = (label, shown) => {
    if (w.dataset.multi) { const c = document.createElement('div'); c.className = 'select__multi-value__label'; c.textContent = label; vc.prepend(c); }
    else {
      const sv = vc.querySelector('.select__single-value') || vc.insertBefore(Object.assign(document.createElement('div'), {className: 'select__single-value'}), input);
      sv.innerHTML = '<span>' + (shown || label) + '</span>';
    }
    const ph = vc.querySelector('.ph'); if (ph) ph.remove(); input.value = ''; close();
  };
  const render = (q) => {
    close();
    let opts = w.dataset.async ? (q.length >= 3 ? PLACES.filter(p => p.toLowerCase().startsWith(q.toLowerCase().split(',')[0])) .map(p => [p]) : [])
                               : JSON.parse(w.dataset.opts).filter(o => o[0].toLowerCase().includes(q.toLowerCase()));
    const box = Object.assign(document.createElement('div'), {id: lb}); box.setAttribute('role', 'listbox');
    if (!opts.length) box.innerHTML = '<div class="empty">No options</div>';
    for (const o of opts) { const d = document.createElement('div'); d.setAttribute('role', 'option'); d.textContent = o[0]; d.onclick = () => choose(o[0], o[1]); box.append(d); }
    document.body.append(box); input.setAttribute('aria-expanded', 'true');
  };
  input.addEventListener('click', () => render(input.value));
  input.addEventListener('input', () => w.dataset.async ? setTimeout(() => render(input.value), 300) : render(input.value));
  input.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
}
document.getElementById('resume').addEventListener('change', (e) => {
  const name = e.target.files[0].name; const holder = e.target.closest('.button-container');
  holder.innerHTML = '<span class="chip">' + name + '</span>';
});
</script></body></html>"""


@pytest.fixture
async def driver():
    d = PlaywrightDriver(["ats.local"])
    await d.start()
    await d.page.set_content(PAGE)
    yield d
    await d.close()


async def test_snapshot_reads_real_widgets(driver):
    fields = {f["field_id"]: f for f in (await driver.snapshot())["fields"]}
    assert "" not in fields  # the combobox's unnamed validation input is skipped
    assert fields["first_name"]["label"] == "First Name" and fields["first_name"]["required"]  # trailing * means required
    assert fields["country"]["type"] == "select" and fields["country"]["required"]
    assert fields["country"]["options"] == ["United States +1", "Canada +1", "Afghanistan +93"]  # read from its own listbox
    assert fields["4033064002"]["options"][-1] == "I don't wish to answer"  # numeric ids are kept
    assert fields["candidate-location"]["type"] == "autocomplete"  # no fixed options
    assert fields["resume"]["label"] == "Resume/CV" and not fields["resume"]["hidden"]  # styled upload, not a honeypot
    assert "question_68338707[]_738777769" in fields


async def test_fill_and_read_back_real_widgets(driver, tmp_path: Path):
    fields = {f["field_id"]: f for f in (await driver.snapshot())["fields"]}
    await driver.fill(fields["country"], "United States +1")
    await driver.fill(fields["4033064002"], "I don't wish to answer")
    await driver.fill(fields["race"], "I don't wish to answer")
    await driver.fill(fields["candidate-location"], "Los Angeles, CA")
    resume = tmp_path / "Alex_Morgan_Resume.pdf"
    resume.write_bytes(b"%PDF-1.4 test")
    await driver.fill(fields["resume"], str(resume))  # the input disappears; the chip with the name confirms it
    back = await driver.read_back()
    assert back["country"]["value"] == "+1"  # compact display; verify accepts it as part of the chosen option
    assert back["4033064002"]["value"] == "I don't wish to answer"
    assert back["race"]["value"] == "I don't wish to answer"  # multi-select chip
    assert back["candidate-location"]["value"] == "Los Angeles, California, United States"  # first suggestion for the city


async def test_unknown_option_is_left_empty(driver):
    fields = {f["field_id"]: f for f in (await driver.snapshot())["fields"]}
    await driver.fill(fields["4033064002"], "Prefer to self-describe")
    assert (await driver.read_back())["4033064002"]["value"] == ""
