from playwright.sync_api import sync_playwright

url = "https://jobs.apple.com/en-in/search?location=india-INDC"

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(3000)
    
    # Run scoring directly and print all cluster groups!
    res = page.evaluate("""() => {
        const EXCLUDE_TAGS = ['NAV', 'FOOTER', 'HEADER', 'SCRIPT', 'STYLE', 'NOSCRIPT', 'INPUT', 'BUTTON', 'FORM', 'SELECT'];
        const isHeader = (el) => ['H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'STRONG', 'B'].includes(el.tagName);
        const allElements = Array.from(document.querySelectorAll('body *'));
        
        const marketingPatterns = [
            '/content/', '/teams', '/locations', '/job-categories', 
            '/career-programs', '/about', '/why-us', '/our-culture', 
            '/contact', '/terms', '/privacy', '/login', '/register', 
            '/signup', '/my-career', '/hourly', '/university'
        ];

        const scoreElement = (el) => {
            if (EXCLUDE_TAGS.includes(el.tagName)) return -100;
            let score = 0;
            const text = (el.innerText || '').trim();
            if (text.length < 10) return -20;
            if (text.length > 1500) return -10;
            
            const links = el.querySelectorAll('a[href]');
            if (links.length > 0) {
                let hasValidJobLink = false;
                let hasMarketingLink = false;
                for (let link of links) {
                    const href = (link.getAttribute('href') || '').toLowerCase();
                    if (href.startsWith('#') || href.startsWith('javascript:')) continue;
                    if (href.includes('/job/') || href.includes('/jobs/') || href.includes('/careers/') || 
                        href.includes('/apply/') || href.includes('/posting/') || href.includes('/details/') ||
                        href.includes('/requisition/') || href.includes('/position/')) {
                        hasValidJobLink = true;
                    } else if (marketingPatterns.some(pat => href.includes(pat))) {
                        hasMarketingLink = true;
                    }
                }
                if (hasValidJobLink) score += 40;
                else if (hasMarketingLink) return -100;
                else score += 10;
            } else {
                return -30;
            }
            return score;
        };
        
        const groups = {};
        allElements.forEach(el => {
            if (!el.parentElement) return;
            const score = scoreElement(el);
            if (score < 15) return;
            
            const parent = el.parentElement;
            const tagName = el.tagName;
            const classSig = Array.from(el.classList).sort().join('.');
            const key = parent.tagName + '>' + tagName + (classSig ? '.' + classSig : '');
            
            if (!groups[key]) {
                groups[key] = { key: key, count: 0, totalScore: 0, sampleText: (el.innerText || '').slice(0, 60) };
            }
            groups[key].count++;
            groups[key].totalScore += score;
        });
        
        return Object.values(groups);
    }""")
    
    for g in sorted(res, key=lambda x: x['totalScore'], reverse=True)[:10]:
        print(f"KEY: {g['key']} | COUNT: {g['count']} | SCORE: {g['totalScore']} | SAMPLE: {g['sampleText']}")
        print("-" * 60)
        
    browser.close()
