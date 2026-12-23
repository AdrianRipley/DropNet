# Hostile neighbours and local programs: measurements of review R-N4b

Not part of the unit tests. Every script stays on the loopback interface and on processes it starts itself;
each takes about a minute. They show problems, they do not assert: read the printed lines.

    export DN_WORK=<an empty scratch folder outside /tmp> DN_SERVICE=_dnx$$._tcp.local.
    export PYTHONPATH=<repository>/node:<repository>/node/tests
    python a_slots.py 3 60            # three silent addresses against a node with the limits of a phone
    python a_slots.py 16 30 always    # sixteen against an always-on node
    python b_churn.py 20 1000         # cost of connections from one address, state after 1000 ruined ones
    python d_mdns.py base | starve 2000 40 | fill 300 40 | burst 40000 | reflect 60
    python f_filter.py                # which announced addresses would be called (nothing is sent)
    python e_web.py                   # the page: foreign requests, 40 silent connections, ruined files
    python g_browser.py [firefox]     # where the secret of the page ends up (stand-in browser, no window)
    python i_rest.py                  # slow neighbours, 1000 ruined requests, memory of the largest import
    ./h_run.sh <repository>/node <python> "$DN_WORK"   # systemd user unit, today's options and stricter ones

`srv.py` is the real `Program` plus a line of measures twice a second (memory, descriptors, tasks, writes).
