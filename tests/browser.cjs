/*
 * browser.cjs - the page, driven in a real browser.
 *
 * Run by tests/test_browser.py, which starts the web front and the
 * worker:
 *
 *     node tests/browser.cjs SCENARIO SITE [SCREENSHOT_DIR]
 *
 * It exits with 0 when the scenario went as expected, and writes the
 * first failure on standard error otherwise. With a third argument, it
 * leaves a screenshot of each view there.
 */

'use strict';

const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');

const [scenario, site, shots] = process.argv.slice(2);

const GAME = [
    '[Event "Friendly game"]', '[Site "?"]', '[Date "2026.11.19"]',
    '[Round "-"]', '[White "MyUsername"]', '[Black "Opponent"]',
    '[Result "1/2-1/2"]', '',
    '1. e4 e5 2. Nf3 Nc6 3. Bc4 Bc5 4. c3 Nf6 5. d3 1/2-1/2', ''
].join('\n');

/* As chess-mail.com writes its games: no empty line after the tags, long
   notation, and the result twice. */
const DOUBLED = [
    '[Event "Match"]', '[Site "www.chess-mail.com"]', '[Date "2026.11.19"]',
    '[Round "1"]', '[White "MyUsername"]', '[Black "Opponent"]',
    '[Result "0-1"]', '[ECO ""]',
    '1.e4 e5', '2.Ng1f3 Nb8c6', '3.Bf1c4 Bf8c5', '0-1', '', '0-1'
].join('\r\n');

const ANONYMOUS = '[White "?"]\n[Black "?"]\n[Result "1/2-1/2"]\n\n1. e4 e5 1/2-1/2\n';

async function shot(page, name) {
    if (shots) {
        await page.screenshot({ path: path.join(shots, name + '.png'), fullPage: true });
    }
}

async function visible(page, selector) {
    return page.locator(selector).isVisible();
}

/** Waits for the result view, whatever the time the worker takes. */
async function untilResult(page) {
    await page.locator('#result').waitFor({ state: 'visible', timeout: 60000 });
}

/** Serves the page under the content security policy of the server. */
async function underPolicy(page) {
    assert.ok(process.env.IANALYZE_WEB_CSP, 'IANALYZE_WEB_CSP is not set');
    await page.route('**/index.php', async (route) => {
        const response = await route.fetch();
        await route.fulfill({
            response,
            headers: Object.assign({}, response.headers(), {
                // The policy of the server, read by test_browser.py in
                // deploy/apache2/ianalyze-web.conf.
                'content-security-policy': process.env.IANALYZE_WEB_CSP
            })
        });
    });
}

const scenarios = {
    /* Archive route, from the paste to the erasing. */
    async archive(page) {
        await page.goto(site + '/index.php');
        assert.equal(await visible(page, '#form'), true);
        assert.equal(await visible(page, '#wait'), false);
        assert.equal(await visible(page, '#result'), false);
        // Without a game, every question is asked.
        assert.equal(await visible(page, '#field-side'), true);
        await shot(page, '1-form-empty');

        await page.fill('#pgn', GAME);
        await page.locator('#pgn-message.success').waitFor();
        assert.equal(
            await page.textContent('#pgn-message'),
            'MyUsername - Opponent, 1/2-1/2, 5 moves'
        );
        // Names and no username: the side is asked, the names are not.
        assert.equal(await visible(page, '#field-side'), true);
        assert.equal(await visible(page, '#field-opponent-name'), false);
        assert.equal(await visible(page, '#field-game-time-control'), true);

        await page.fill('#usernames', 'myusername');
        await page.locator('#field-side').waitFor({ state: 'hidden' });
        await page.fill('#rating', '1500');
        await page.fill('#usual_time_control', '15+10');
        await page.fill('#goal', 'the early queen sortie');
        await shot(page, '2-form-filled');

        // The archive comes by itself once the analysis is done.
        const handed = page.waitForEvent('download', { timeout: 60000 });
        await page.click('#submit');
        await page.locator('#wait').waitFor({ state: 'visible' });
        assert.equal(await visible(page, '#form'), false);
        // The archive is held back a moment: until the page has it, the
        // result cannot be left.
        let letGo;
        const held = new Promise((resolve) => { letGo = resolve; });
        await page.route('**/download.php*', async (route) => {
            await held;
            await route.continue();
        });
        await untilResult(page);
        assert.equal(await page.isDisabled('#another'), true);
        letGo();
        const first = await handed;
        await page.unroute('**/download.php*');
        await page.locator('#another:enabled').waitFor();
        assert.match(first.suggestedFilename(), /^analysis-game-\d{8}-\d{6}\.zip$/);
        assert.equal(await first.failure(), null);
        assert.equal(await visible(page, '#wait'), false);
        await shot(page, '4-result-archive');

        const prompt = await page.inputValue('#prompt');
        assert.match(prompt, /Prompt produced by ianalyze-web/);
        assert.match(prompt, /in general: myusername/);
        assert.match(prompt, /about 1500 Elo, declared by the player/);
        assert.equal(await visible(page, '#download'), true);

        await page.click('#copy');
        await page.locator('#result-message.success').waitFor();
        assert.equal(await page.textContent('#result-message'), 'Prompt copied.');
        assert.equal(await page.evaluate(() => navigator.clipboard.readText()), prompt);

        // The page has taken the archive, and the server has erased
        // everything: the result only exists here.
        await page.locator('#download:has-text("Save the archive again")').waitFor();
        const id = prompt.match(/analysis-game-\d{8}-\d{6}/)[0];
        assert.equal(await page.evaluate(() => sessionStorage.getItem('ianalyze-web.job')), null);
        assert.match(await page.getAttribute('#download', 'href'), /^blob:/);
        const [download] = await Promise.all([
            page.waitForEvent('download'),
            page.click('#download')
        ]);
        assert.equal(download.suggestedFilename(), id + '.zip');
        assert.equal(await download.failure(), null);
        const saved = require('node:fs').readFileSync(await download.path());
        assert.equal(saved.subarray(0, 2).toString('latin1'), 'PK');

        // Leaving the result asks nothing of the server, and the game is
        // gone from the form.
        await page.click('#another');
        await page.locator('#form').waitFor({ state: 'visible' });
        assert.equal(await visible(page, '#result'), false);
        // Another game starts from an empty form, but for the answers
        // that the browser keeps from one game to the next.
        assert.equal(await page.inputValue('#pgn'), '');
        assert.equal(await page.inputValue('#goal'), '');
        assert.equal(await page.textContent('#pgn-message'), '');
        assert.equal(await page.inputValue('#usernames'), 'myusername');
        assert.equal(await page.inputValue('#rating'), '1500');
        assert.equal(await page.inputValue('#usual_time_control'), '15+10');
    },

    /* Prompt route: nothing to download. */
    async prompt(page) {
        await page.goto(site + '/index.php');
        await page.fill('#pgn', GAME);
        await page.check('input[name="route"][value="prompt"]');
        // English unless told otherwise; the choice reaches the prompt.
        assert.equal(await page.inputValue('#language'), 'en');
        // English has a single form of address: not asked.
        assert.equal(await visible(page, '#field-formality'), false);
        await page.selectOption('#language', 'fr');
        assert.equal(await visible(page, '#field-formality'), true);
        await page.selectOption('#formality', 'informal');
        await page.selectOption('#commentary', 'light');
        await page.selectOption('#tone', 'direct');
        await page.click('#submit');
        await untilResult(page);
        assert.equal(await visible(page, '#download'), false);
        assert.match(await page.inputValue('#prompt'), /1\. e4 e5 2\. Nf3 Nc6/);
        assert.match(await page.inputValue('#prompt'), /detailed, in French, /);
        assert.match(await page.inputValue('#prompt'), /the informal form of address/);
        assert.match(await page.inputValue('#prompt'), /comment on few moves/);
        assert.match(await page.inputValue('#prompt'), /in a direct tone/);
        assert.match(await page.textContent('#result-how'), /no attachment is needed/);
        // Nothing left on the server, and nothing to ask it after a reload.
        await page.waitForFunction(
            () => sessionStorage.getItem('ianalyze-web.job') === null
        );
        // Leaving with the result asks for a confirmation.
        let asked = 0;
        page.on('dialog', (dialog) => { asked += 1; dialog.accept(); });
        await page.reload();
        assert.equal(asked, 1);
        assert.equal(await visible(page, '#form'), true);
        await shot(page, '5-result-prompt');
    },

    /* A game that is not one: warned in the page, refused by the server. */
    async refused(page) {
        await page.goto(site + '/index.php');
        await page.fill('#pgn', '1. e4 e5 2. Ke3 *');
        await page.locator('#pgn-message.error').waitFor();
        assert.match(await page.textContent('#pgn-message'), /Ke3/);
        // Unknown game: every question is asked.
        assert.equal(await visible(page, '#field-opponent-name'), true);
        await page.fill('#goal', 'kept after the refusal');
        await page.click('#submit');
        await page.locator('#alert').waitFor({ state: 'visible', timeout: 60000 });
        assert.match(await page.textContent('#alert-text'), /Ke3/);
        assert.equal(await visible(page, '#form'), true);
        assert.equal(await page.inputValue('#goal'), 'kept after the refusal');
        await shot(page, '6-refused');
        await page.click('#alert-close');
        assert.equal(await visible(page, '#alert'), false);

        // Nothing given at all: the page says so, without asking the server.
        await page.fill('#pgn', '   ');
        await page.click('#submit');
        assert.equal(await page.textContent('#alert-text'), 'Paste a game first.');

        // Too large for the front: said at once.
        await page.fill('#pgn', '1. e4 e5 ' + '{' + 'x'.repeat(200000) + '} 1/2-1/2');
        await page.click('#submit');
        assert.equal(
            await page.textContent('#alert-text'),
            'This game is too large to be analyzed here.'
        );
    },

    /* Questions that depend on the game, and the Lichess origin. */
    async questions(page) {
        await page.goto(site + '/index.php');
        await page.fill('#pgn', ANONYMOUS);
        await page.locator('#pgn-message.success').waitFor();
        assert.equal(await page.textContent('#pgn-message'), '? - ?, 1/2-1/2, 1 move');
        // No name in the game, no side yet: the side is asked first, a
        // name would have no tag to go to.
        for (const field of ['side', 'game-time-control']) {
            assert.equal(await visible(page, '#field-' + field), true, field);
        }
        for (const field of ['player-name', 'opponent-name']) {
            assert.equal(await visible(page, '#field-' + field), false, field);
        }
        await page.check('input[name="side"][value="white"]');
        for (const field of ['player-name', 'opponent-name']) {
            assert.equal(await visible(page, '#field-' + field), true, field);
        }
        // A username fills the tag of the player: the name is not asked.
        await page.fill('#usernames', 'Zoe');
        await page.locator('#field-player-name').waitFor({ state: 'hidden' });
        assert.equal(await visible(page, '#field-side'), true);
        assert.equal(await visible(page, '#field-opponent-name'), true);
        // Back to "Not saying": the names go away again.
        await page.check('input[name="side"][value=""]');
        assert.equal(await visible(page, '#field-opponent-name'), false);

        // The side read in the tags, the opponent without a name: asked.
        await page.fill('#usernames', 'MyUsername');
        await page.fill('#pgn', GAME.replace('"Opponent"', '"?"'));
        await page.locator('#field-side').waitFor({ state: 'hidden' });
        assert.equal(await visible(page, '#field-opponent-name'), true);
        assert.equal(await visible(page, '#field-player-name'), false);
        await page.fill('#usernames', 'Zoe');

        await page.fill('#pgn', GAME.replace('[Result "1/2-1/2"]', '[Result "1/2-1/2"]\n[TimeControl "600+5"]'));
        await page.locator('#field-game-time-control').waitFor({ state: 'hidden' });

        await page.check('input[name="origin"][value="lichess"]');
        assert.equal(await visible(page, '#origin-pgn'), false);
        assert.equal(await visible(page, '#source'), true);
        // Lichess gives the names, the ratings and the time control:
        // never asked, whatever the side. The side is asked unless a
        // username or the address tells it.
        await page.locator('#field-side').waitFor({ state: 'hidden' });
        await page.fill('#usernames', '');
        await page.locator('#field-side').waitFor({ state: 'visible' });
        await page.check('input[name="side"][value="white"]');
        for (const field of ['player-name', 'opponent-name', 'game-time-control', 'rating']) {
            assert.equal(await visible(page, '#field-' + field), false, field);
        }
        // The rating is asked again for a pasted game.
        await page.check('input[name="origin"][value="pgn"]');
        await page.locator('#field-rating').waitFor({ state: 'visible' });
        await page.check('input[name="origin"][value="lichess"]');
        await page.locator('#field-rating').waitFor({ state: 'hidden' });
        await page.check('input[name="side"][value=""]');
        await page.fill('#source', 'AbCdEfGh');
        assert.equal(await visible(page, '#field-side'), true);
        await page.fill('#source', 'https://lichess.org/game/AbCdEfGh/white#0');
        await page.locator('#field-side').waitFor({ state: 'hidden' });
        await page.fill('#source', 'https://lichess.org/AbCdEfGh/BLACK');
        await page.waitForTimeout(500);
        assert.equal(await visible(page, '#field-side'), false);
        await page.fill('#source', 'https://lichess.org/AbCdEfGh');
        await page.locator('#field-side').waitFor({ state: 'visible' });
        await page.fill('#source', '');
        assert.equal(await visible(page, '#field-side'), true);
        await page.click('#submit');
        assert.equal(
            await page.textContent('#alert-text'),
            'Give the address of a Lichess game first.'
        );
        await page.fill('#source', 'https://example.org/abcdefgh');
        await page.click('#submit');
        await page.locator('#alert-text:has-text("URL not recognized")').waitFor({ timeout: 60000 });
    },

    /* Settings kept in the browser, then forgotten. */
    async settings(page) {
        await page.goto(site + '/index.php');
        await page.fill('#pgn', '1. e4 e5 2. Ke3 *');
        await page.fill('#usernames', 'Zoe, zoe2');
        await page.fill('#rating', '1450');
        await page.fill('#annotator', 'Model (Maker)');
        await page.selectOption('#language', 'fr');
        await page.selectOption('#formality', 'formal');
        await page.selectOption('#commentary', 'detailed');
        await page.selectOption('#tone', 'direct');
        await page.fill('#goal', 'not kept');
        await page.click('#submit');
        await page.locator('#alert').waitFor({ state: 'visible', timeout: 60000 });

        await page.goto(site + '/index.php');
        assert.equal(await page.inputValue('#usernames'), 'Zoe, zoe2');
        assert.equal(await page.inputValue('#rating'), '1450');
        assert.equal(await page.inputValue('#annotator'), 'Model (Maker)');
        assert.equal(await page.inputValue('#language'), 'fr');
        assert.equal(await visible(page, '#field-formality'), true);
        assert.equal(await page.inputValue('#formality'), 'formal');
        assert.equal(await page.inputValue('#commentary'), 'detailed');
        assert.equal(await page.inputValue('#tone'), 'direct');
        assert.equal(await page.inputValue('#goal'), '');
        // "Forget" empties the whole form, not only what was kept.
        await page.fill('#pgn', GAME);
        await page.fill('#goal', 'to be cleared');
        await page.check('input[name="route"][value="prompt"]');
        await page.check('input[name="origin"][value="lichess"]');
        await page.fill('#source', 'https://lichess.org/AbCdEfGh');
        await page.click('#forget');
        for (const field of ['usernames', 'rating', 'annotator', 'goal', 'pgn', 'source']) {
            assert.equal(await page.inputValue('#' + field), '', field);
        }
        assert.equal(await page.isChecked('input[name="route"][value="zip"]'), true);
        assert.equal(await page.isChecked('input[name="origin"][value="pgn"]'), true);
        assert.equal(await visible(page, '#pgn'), true);
        assert.equal(await page.textContent('#pgn-message'), '');
        assert.equal(await page.inputValue('#language'), 'en');
        assert.equal(await visible(page, '#field-formality'), false);
        assert.equal(await page.inputValue('#commentary'), 'standard');
        assert.equal(await page.inputValue('#tone'), 'friendly');
        await page.goto(site + '/index.php');
        assert.equal(await page.inputValue('#usernames'), '');
        // A language kept by the browser that the list no longer
        // offers: the list goes back to its first choice.
        await page.evaluate(() => localStorage.setItem(
            'ianalyze-web.settings', JSON.stringify({ language: 'xx' })
        ));
        await page.goto(site + '/index.php');
        assert.equal(await page.inputValue('#language'), 'en');
    },

    /* The wait, with an engine that never answers: progress, reload, busy. */
    async waiting(page, context) {
        await page.goto(site + '/index.php');
        await page.fill('#pgn', GAME);
        await page.click('#submit');
        await page.locator('#wait-phase:has-text("Stockfish evaluates")').waitFor({ timeout: 60000 });
        // The page counts moves, the server plies: 9 plies are 5 moves.
        assert.match(await page.textContent('#wait-phase'), /move 1 of 5\./);
        assert.match(await page.textContent('#wait-message'), /Stockfish: ply 1\/9 \(e4\)/);
        await shot(page, '3-wait');

        // Another visitor: the server only runs one analysis.
        const other = await context.newPage();
        await other.goto(site + '/index.php');
        await other.fill('#pgn', GAME);
        await other.click('#submit');
        await other.locator('#alert').waitFor({ state: 'visible' });
        assert.match(await other.textContent('#alert-text'), /Another analysis is under way/);
        assert.equal(await visible(other, '#form'), true);
        await shot(other, '7-busy');
        await other.close();

        // A reload does not lose the analysis.
        page.on('dialog', (dialog) => dialog.accept());
        await page.reload();
        await page.locator('#wait').waitFor({ state: 'visible' });
        await page.locator('#wait-phase:has-text("Stockfish evaluates")').waitFor({ timeout: 60000 });
    },

    /* A reload when the analysis has just ended, unknown to the page. */
    async ended(page) {
        await page.goto(site + '/index.php');
        await page.fill('#pgn', GAME);
        // The requests for news are lost: the analysis ends on the
        // server, and the page still waits.
        await page.route('**/status.php*', (route) => route.abort());
        await page.click('#submit');
        await page.locator('#wait').waitFor({ state: 'visible' });
        await page.locator('#wait-message.error:has-text("Connection lost")').waitFor();
        await page.waitForTimeout(5000);
        assert.equal(await visible(page, '#wait'), true);
        await page.unroute('**/status.php*');
        // The return is slower than a round of the worker: without the
        // delay, on one machine, the page would have its result before
        // the worker heard of the departure, whatever the departure says.
        await page.route('**/status.php*', async (route) => {
            await new Promise((resolve) => setTimeout(resolve, 500));
            await route.continue();
        });

        // The reload says "leaving", never "I hold the result": the
        // result is there when the page comes back.
        page.on('dialog', (dialog) => dialog.accept());
        await page.reload();
        await untilResult(page);
        assert.match(await page.inputValue('#prompt'), /Prompt produced by ianalyze-web/);
        await page.locator('#download:has-text("Save the archive again")').waitFor();
        await page.waitForFunction(() => sessionStorage.getItem('ianalyze-web.job') === null);
        // The time for the server to hear that the result is held.
        await page.waitForTimeout(1500);
    },

    /* A tab closed while it takes its archive: the result is erased. */
    async leaving(page, context) {
        await page.goto(site + '/index.php');
        await page.fill('#pgn', GAME);
        // The archive never arrives: the page shows a result that it
        // does not hold yet.
        await page.route('**/download.php*', () => {});
        await page.click('#submit');
        await untilResult(page);
        const id = await page.evaluate(() => sessionStorage.getItem('ianalyze-web.job'));
        assert.match(id, /^[0-9a-f]{32}$/);

        // download.php is no heartbeat: the other page may ask it.
        const watcher = await context.newPage();
        await watcher.goto(site + '/index.php');
        const probe = () => watcher.evaluate(async (job) => {
            const answer = await fetch('download.php?id=' + job, { method: 'HEAD' });
            return answer.status;
        }, id);
        assert.equal(await probe(), 200);
        await page.close({ runBeforeUnload: true });
        await watcher.waitForTimeout(6000);
        assert.equal(await probe(), 404);
    },

    /* A server that does not answer: the page says so, and tries again. */
    async silent(page) {
        // The clock of the page is driven from here.
        await page.clock.install();
        await page.goto(site + '/index.php');
        await page.fill('#pgn', GAME);

        // The deposit is never answered.
        await page.route('**/submit.php', () => {});
        await page.click('#submit');
        assert.equal(await page.isDisabled('#submit'), true);
        await page.clock.fastForward(61000);
        await page.locator('#alert-text:has-text("could not be reached")').waitFor();
        assert.equal(await page.isDisabled('#submit'), false);
        await page.unroute('**/submit.php');

        // The deposit goes through, the requests for news are never
        // answered.
        await page.route('**/status.php*', () => {});
        await page.click('#submit');
        await page.locator('#wait').waitFor({ state: 'visible' });
        await page.clock.fastForward(31000);
        await page.locator('#wait-message.error:has-text("Connection lost")').waitFor();
        // The page asks again by itself once the server answers.
        await page.unroute('**/status.php*');
        await page.clock.fastForward(4000);
        await page.locator('#wait-phase:has-text("Stockfish evaluates")').waitFor({ timeout: 60000 });
    },

    /* A game that is not over: said under the area, and not sent. */
    async unfinished(page) {
        const deposits = [];
        page.on('request', (request) => {
            if (request.url().includes('submit.php')) { deposits.push(request.url()); }
        });
        await page.goto(site + '/index.php');
        await page.fill('#pgn', GAME.replace(/1\/2-1\/2/g, '*'));
        await page.locator('#pgn-message.error').waitFor();
        assert.equal(
            await page.textContent('#pgn-message'),
            'MyUsername - Opponent, *, 5 moves. This game is not finished: '
                + 'only a complete game is analyzed here.'
        );
        // The game was read all the same: its players are not asked.
        assert.equal(await visible(page, '#field-opponent-name'), false);
        // No analysis is started, and nobody is told how to get one.
        await page.click('#submit');
        await page.locator('#alert').waitFor({ state: 'visible' });
        assert.equal(
            await page.textContent('#alert-text'),
            'This game is not finished: only a complete game is analyzed here.'
        );
        assert.equal(await visible(page, '#form'), true);
        await page.waitForTimeout(1000);
        assert.deepEqual(deposits, []);
        await page.click('#alert-close');

        // Over on the board, or by a result after the moves: no remark.
        for (const game of ['1. f3 e5 2. g4 Qh4# *', '1. e4 e5 1-0', '[Result "0-1"]\n\n1. e4 e5 *']) {
            await page.fill('#pgn', game);
            await page.locator('#pgn-message.success').waitFor();
        }
        await page.waitForTimeout(1500);
    },

    /* A result written twice does not make the page call a game unreadable. */
    async doubled(page) {
        await page.goto(site + '/index.php');
        await page.fill('#pgn', DOUBLED);
        await page.locator('#pgn-message.success').waitFor();
        assert.equal(
            await page.textContent('#pgn-message'),
            'MyUsername - Opponent, 0-1, 3 moves'
        );
        // The game names both players: their names are not asked, and
        // the username settles the side.
        assert.equal(await visible(page, '#field-opponent-name'), false);
        await page.fill('#usernames', 'myusername');
        await page.locator('#field-side').waitFor({ state: 'hidden' });
        // What is sent is the text as it was given, and the server reads it.
        const sent = page.waitForRequest('**/submit.php');
        await page.click('#submit');
        const body = new URLSearchParams((await sent).postData());
        assert.equal(body.get('pgn').replace(/\r\n/g, '\n'), DOUBLED.replace(/\r\n/g, '\n'));
        await untilResult(page);
        assert.match(await page.inputValue('#prompt'), /Prompt produced by ianalyze-web/);
        await page.waitForFunction(() => sessionStorage.getItem('ianalyze-web.job') === null);
        await page.waitForTimeout(1500);
    },

    /* A PGN file is read by the browser, and lands in the area. */
    async file(page) {
        const requests = [];
        page.on('request', (request) => requests.push(request.method() + ' ' + request.url()));
        await page.goto(site + '/index.php');
        const before = requests.length;

        await page.setInputFiles('#pgn-file', {
            name: 'game.pgn', mimeType: 'application/x-chess-pgn', buffer: Buffer.from(GAME, 'utf8'),
        });
        await page.locator('#pgn-message.success').waitFor();
        assert.equal(await page.inputValue('#pgn'), GAME);
        // Choosing a file sends nothing.
        assert.equal(requests.length, before);

        // An older program wrote this one in Windows-1252, with a mark of
        // byte order in front of the other: both are read.
        const named = GAME.replace('MyUsername', 'Ren\u00e9');
        await page.setInputFiles('#pgn-file', {
            name: 'latin.pgn', mimeType: 'text/plain', buffer: Buffer.from(named, 'latin1'),
        });
        await page.waitForFunction(() => document.getElementById('pgn').value.includes('Ren\u00e9'));
        await page.setInputFiles('#pgn-file', {
            name: 'bom.pgn', mimeType: 'text/plain', buffer: Buffer.from('\ufeff' + GAME, 'utf8'),
        });
        await page.waitForFunction((game) => document.getElementById('pgn').value === game, GAME);

        // Too large: refused before the journey, and the area is emptied.
        await page.setInputFiles('#pgn-file', {
            name: 'huge.pgn', mimeType: 'text/plain', buffer: Buffer.alloc(200001, 0x20),
        });
        await page.locator('#pgn-message.error:has-text("too large")').waitFor();
        assert.equal(await page.inputValue('#pgn'), '');

        // The game opened from a file is analyzed like a pasted one.
        await page.setInputFiles('#pgn-file', {
            name: 'game.pgn', mimeType: 'text/plain', buffer: Buffer.from(GAME, 'utf8'),
        });
        await page.locator('#pgn-message.success').waitFor();
        await page.check('input[name="route"][value="prompt"]');
        await page.click('#submit');
        await page.locator('#result:not([hidden])').waitFor({ timeout: 60000 });
    },

    /* An archive that never arrives does not hold the result for ever. */
    async stalled(page) {
        // The clock of the page is driven from here: two minutes pass
        // in a moment.
        await page.clock.install();
        await page.route('**/download.php*', () => {
            // Never answered.
        });
        await page.goto(site + '/index.php');
        await page.fill('#pgn', GAME);
        await page.click('#submit');
        await untilResult(page);
        assert.equal(await page.isDisabled('#another'), true);
        assert.equal(await page.textContent('#download'), 'Fetching the archive...');

        await page.clock.fastForward(121000);
        await page.locator('#another:enabled').waitFor();
        // The link falls back on the server, which still has the archive.
        assert.match(await page.getAttribute('#download', 'href'), /^download\.php\?id=[0-9a-f]{32}$/);
        assert.equal(await page.textContent('#download'), 'Download the archive');
    },

    /* A closed tab stops its analysis within seconds, a reloaded one not. */
    async closing(page, context) {
        await page.goto(site + '/index.php');
        await page.fill('#pgn', GAME);
        await page.click('#submit');
        await page.locator('#wait-phase:has-text("Stockfish evaluates")').waitFor({ timeout: 60000 });
        const id = await page.evaluate(() => sessionStorage.getItem('ianalyze-web.job'));
        assert.match(id, /^[0-9a-f]{32}$/);

        // A reload says "leaving" too, then asks for news again: the
        // analysis is still there well after the grace period.
        page.on('dialog', (dialog) => dialog.accept());
        await page.reload();
        await page.locator('#wait-phase:has-text("Stockfish evaluates")').waitFor({ timeout: 60000 });
        await page.waitForTimeout(4000);
        assert.equal(await visible(page, '#wait'), true);

        // The tab is closed for good. Asking for news would be a
        // heartbeat, and would keep the analysis: the other page waits,
        // then asks once.
        const watcher = await context.newPage();
        await watcher.goto(site + '/index.php');
        await page.close({ runBeforeUnload: true });
        await watcher.waitForTimeout(6000);
        const code = await watcher.evaluate(async (job) => {
            const answer = await fetch('status.php?id=' + job);
            return answer.status;
        }, id);
        assert.equal(code, 404);
    },

    /* The page, as the content security policy of the server wants it. */
    async policy(page) {
        const refused = [];
        page.on('console', (message) => {
            if (message.type() === 'error') {
                refused.push(message.text());
            }
        });
        await underPolicy(page);
        await page.goto(site + '/index.php');
        await page.fill('#pgn', GAME);
        await page.locator('#pgn-message.success').waitFor();
        await page.click('#submit');
        await untilResult(page);
        await page.click('#copy');
        await page.locator('#result-message.success').waitFor();
        // The icon is an image of the site: the policy lets it in.
        const icon = await page.evaluate(() => new Promise((resolve) => {
            const image = new Image();
            image.onload = () => resolve(image.naturalWidth > 0);
            image.onerror = () => resolve(false);
            image.src = document.querySelector('link[rel="icon"]').href;
        }));
        assert.equal(icon, true);
        assert.deepEqual(refused, []);
    },

    /* The archive is handed over, and saved again, under the policy. */
    async policyArchive(page) {
        const refused = [];
        page.on('console', (message) => {
            if (message.type() === 'error') {
                refused.push(message.text());
            }
        });
        await underPolicy(page);
        const handed = page.waitForEvent('download', { timeout: 60000 });
        await page.goto(site + '/index.php');
        await page.fill('#pgn', GAME);
        await page.click('#submit');
        await untilResult(page);
        assert.equal(await (await handed).failure(), null);
        await page.locator('#download:has-text("Save the archive again")').waitFor();
        const [download] = await Promise.all([
            page.waitForEvent('download'),
            page.click('#download')
        ]);
        assert.equal(await download.failure(), null);
        assert.deepEqual(refused, []);
    }
};

(async () => {
    const browser = await chromium.launch();
    const context = await browser.newContext({
        viewport: { width: 1280, height: 800 },
        deviceScaleFactor: shots ? 2 : 1,
        permissions: ['clipboard-read', 'clipboard-write'],
        acceptDownloads: true
    });
    try {
        assert.ok(scenarios[scenario], 'unknown scenario: ' + scenario);
        await scenarios[scenario](await context.newPage(), context);
    } catch (error) {
        process.stderr.write(String(error && error.stack ? error.stack : error) + '\n');
        process.exitCode = 1;
    } finally {
        await browser.close();
    }
})();
