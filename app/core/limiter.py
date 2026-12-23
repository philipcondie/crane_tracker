from slowapi import Limiter
from slowapi.util import get_remote_address

# The default key_style ("url") counts each path separately, so varying the ID in
# /cranes/{crane_id}/... would sidestep the limit. "endpoint" counts per route.
limiter = Limiter(key_func=get_remote_address, key_style="endpoint")
