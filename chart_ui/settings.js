  function bindSettings(){
    const byId = id => document.getElementById(id);
    const panel = byId('setPanel'), form = byId('preferences');
    const wheels = [
      ['width', 'bw', 'cfgBw'], ['threshold', 'thr', 'cfgThr'], ['histogram', 'hist', 'cfgHist']
    ];
    const views = [
      ['day', 'dagg', 'd', 'dInput'], ['minute', 'min', 'min', 'bmInput']
    ];
    function syncWheel([name, key, id]){
      const input = byId(id);
      input.disabled = CFG[key].auto = byId(id + 'Auto').checked;
      if (Number.isSafeInteger(+input.value) && +input.value > 0) CFG[key].step = +input.value;
    }
    wheels.forEach(row => {
      byId(row[2]).addEventListener('change', () => syncWheel(row));
      byId(row[2] + 'Auto').addEventListener('change', () => syncWheel(row));
    });
    for (const id of ['cfgYHalf','cfgYStep']){
      byId(id).addEventListener('change', () => { CFG.yTop = id === 'cfgYHalf' ? 'half' : 'step'; });
    }

    const message = byId('message');
    let saved, source, revision, busy = false, timer;
    // Reopening the same offline report should also reuse successful file-picker saves.
    const cacheKey = 'rime-chart:' + window.location?.pathname;
    const generation = document.querySelector('time')?.textContent;
    function cache(){
      try { localStorage.setItem(cacheKey, JSON.stringify({generation,source})); } catch (_) {}
    }
    function open(){
      fill(saved);
      message.textContent = '';
      panel.showModal();
    }
    function close(){
      if (busy || !panel.open) return;
      fill(saved);
      panel.close();
    }
    SET_CLOSE = close;
    for (const id of ['ttl','setOpen']) byId(id).addEventListener('click', open);
    for (const id of ['setClose','cancel']) byId(id).addEventListener('click', close);
    panel.addEventListener('cancel', e => { e.preventDefault(); close(); });
    panel.addEventListener('click', e => { if (e.target === panel) close(); });

    // HTML controls define the defaults, allowed choices and numeric bounds.
    const controls = Array.from(form.elements).filter(el => el.name);
    const names = [...new Set(controls.map(el => el.name))];
    const field = name => form.elements.namedItem(name);
    function collect(){
      const values = {};
      for (const name of names){
        const el = field(name);
        values[name] = el.type === 'checkbox' ? el.checked : el.type === 'number' ? +el.value : el.value;
      }
      return values;
    }
    const defaults = collect();
    function fill(values){
      for (const name of names){
        const el = field(name);
        if (el.type === 'checkbox') el.checked = values[name];
        else el.value = String(values[name]);
      }
      wheels.forEach(syncWheel);
      CFG.yTop = values.axis_top;
    }
    function parse(text){
      const values = {...defaults};
      for (const line of text.split(/\r?\n/)){
        const match = line.match(/^\s*([a-z_]+)\s*:\s*([^#\s]+)\s*(?:#.*)?$/);
        if (!match || !names.includes(match[1])) continue;
        const [, name, value] = match, el = field(name);
        if (el.type === 'checkbox'){
          if (/^(true|yes|on|1|false|no|off|0)$/.test(value)) values[name] = /^(true|yes|on|1)$/.test(value);
        } else if (el.type === 'number'){
          if (/^-?\d+$/.test(value) && +value >= +el.min && +value <= +el.max) values[name] = +value;
        } else if (Array.from(el.options || el).some(o => o.value === value)){
          values[name] = value;
        }
      }
      return values;
    }
    function apply(values){
      saved = values;
      fill(values);
      byId('s-min').checked = values.view === 'minute';
      byId('s-dagg').checked = values.view === 'day';
      setOpt('avg', values.average);
      setOpt('wd', values.weekday);
      byId('daily').open = values.details_open;
      CFG.histWidth = values.histogram_width;
      HSTAT.mode = null;
      for (const [name, mode, prefix, width] of views){
        const metric = values[name + '_metric'], button = byId(prefix + 'ThMetric');
        byId(width).value = values[name + '_width'];
        THV[mode] = {words:values[name + '_words'], keys:values[name + '_keys']};
        button.setAttribute('data-metric', metric);
        button.textContent = metric === 'keys' ? '按键次数' : '上屏字数';
        byId(prefix + 'Thresh').value = THV[mode][metric];
      }
      for (const id of ['dHint','bmHint','dThHint','minThHint']) byId(id).textContent = '';
    }
    byId('capture').addEventListener('click', () => {
      const values = collect();
      values.view = chkOn('s-min') ? 'minute' : 'day';
      values.average = OPT.avg;
      values.weekday = OPT.wd;
      values.details_open = byId('daily').open;
      values.histogram_width = +byId('hBin').value;
      for (const [name, mode, prefix, width] of views){
        const metric = byId(prefix + 'ThMetric').getAttribute('data-metric');
        values[name + '_width'] = +byId(width).value;
        values[name + '_metric'] = metric;
        for (const key of ['words','keys']){
          values[name + '_' + key] = key === metric ? thOf(prefix + 'Thresh') : THV[mode][key];
        }
      }
      fill(values);
    });
    byId('reset').addEventListener('click', () => {
      // Never change recording preferences implicitly while resetting the charts.
      fill({...defaults, keylog_timestamp: field('keylog_timestamp').checked});
      message.textContent = '已重置图表选项，保存后生效。按键记录开关保持原值。';
    });

    async function request(values){
      const response = await fetch('http://127.0.0.1:47322/settings', {
        method: values ? 'POST' : 'GET',
        headers: {'X-Chart-Token': window.CHART_TOKEN, 'Content-Type':'application/json'},
        body: values ? JSON.stringify({values, revision}) : undefined,
        signal: AbortSignal.timeout(4000), redirect: 'error'
      });
      if (response.status === 409) throw Error('配置已在外部修改，请刷新页面后重试。');
      if (!response.ok) throw Error('无法读写 settings.yaml，请检查文件格式和写入权限。');
      return response.json();
    }
    // PowerShell-only installations can grant access to one file in Chromium.
    async function saveFile(values){
      if (!window.showOpenFilePicker) throw Error('请运行查看每日统计.bat 启动本机服务，或使用 Edge / Chrome 打开。');
      const [handle] = await window.showOpenFilePicker({types:[{description:'settings.yaml', accept:{'text/plain':['.yaml']}}]});
      if (handle.name !== 'settings.yaml') throw Error('请选择统计文件夹里的 settings.yaml。');
      const text = await (await handle.getFile()).text();
      if (text.replace(/\r/g,'') !== source.replace(/\r/g,'')) throw Error('文件与页面配置不一致，请重新生成图表。');
      const remaining = new Set(names);
      const result = text.replace(/^([ \t]*)([a-z_]+)([ \t]*:[ \t]*)([^#\s]*)([ \t]*(?:#[^\r\n]*)?)$/gm,
        (line, space, key, sep, value, comment) => {
          if (!names.includes(key)) return line;
          if (!remaining.delete(key)) throw Error('配置出现重复字段，请检查 settings.yaml。');
          return space + key + sep + values[key] + comment;
        });
      const updated = result + (remaining.size ? '\n' + Array.from(remaining,k => k+': '+values[k]+'\n').join('') : '');
      const stream = await handle.createWritable();
      await stream.write(updated);
      await stream.close();
      return {source: updated};
    }
    form.addEventListener('submit', async e => {
      e.preventDefault();
      if (busy) return;
      for (const [, , id] of wheels){
        const el = byId(id);
        if (el.disabled && (!Number.isSafeInteger(+el.value) || +el.value < 1)) el.value = saved[el.name];
      }
      const values = collect();
      busy = true;
      byId('save').disabled = true;
      try {
        const result = await (revision ? request(values) : saveFile(values));
        source = result.source;
        revision = result.revision;
        cache();
        apply(values);
        panel.close();
        renderActive();
        const toast = byId('toast');
        toast.textContent = '设置已保存到 settings.yaml';
        toast.style.display = 'block';
        clearTimeout(timer);
        timer = setTimeout(() => toast.style.display = 'none', 2600);
      } catch (err){
        message.textContent = err.name === 'AbortError' ? '已取消，设置未保存。' :
          err.name === 'Error' ? err.message : '保存失败，请检查权限或重新运行查看每日统计.bat。';
      } finally {
        busy = false;
        byId('save').disabled = false;
      }
    });
    source = new TextDecoder().decode(Uint8Array.from(atob(window.CHART_CONFIG), c => c.charCodeAt(0)));
    try {
      const last = JSON.parse(localStorage.getItem(cacheKey));
      if (last && last.generation === generation && typeof last.source === 'string') source = last.source;
    } catch (_) {}
    apply(parse(source));
    if (window.CHART_TOKEN){
      const before = source;
      request().then(result => {
        if (busy || source !== before) return;
        revision = result.revision;
        source = result.source;
        cache();
        if (source === before) return;
        if (panel.open){
          source = before;
          revision = null;
          message.textContent = '配置已在外部修改，请刷新页面。';
          return;
        }
        apply(parse(source));
        renderActive();
      }).catch(() => { /* Keep the embedded settings and offer the file picker. */ });
    }
  }
