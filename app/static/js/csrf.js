/**
 * CSRF Token Utility for AJAX Requests
 * Ensures all AJAX requests include Django's CSRF token
 */

// Get Django's masked CSRF token without exposing the CSRF cookie to JavaScript.
function getCSRFToken() {
    const tokenElement = document.querySelector('meta[name="csrf-token"]');
    return tokenElement ? tokenElement.content : '';
}

// Add CSRF token to fetch requests
function fetchWithCSRF(url, options = {}) {
    const csrfToken = getCSRFToken();

    // Initialize headers if not present
    if (!options.headers) {
        options.headers = {};
    }

    // Add CSRF token to headers
    if (csrfToken) {
        options.headers['X-CSRFToken'] = csrfToken;
    }

    // Set content type if not already set and body is JSON
    if (options.body && typeof options.body === 'object' && !options.headers['Content-Type']) {
        options.headers['Content-Type'] = 'application/json';
        options.body = JSON.stringify(options.body);
    }

    return fetch(url, options);
}

// jQuery AJAX setup (if using jQuery)
if (typeof $ !== 'undefined') {
    $.ajaxSetup({
        beforeSend: function(xhr, settings) {
            if (!(/^(GET|HEAD|OPTIONS|TRACE)$/.test(settings.type)) && !this.crossDomain) {
                xhr.setRequestHeader("X-CSRFToken", getCSRFToken());
            }
        }
    });
}

// Export for ES6 modules
if (typeof module !== 'undefined' && module.exports) {
    module.exports = {
        getCSRFToken,
        fetchWithCSRF
    };
}
