python3 -B -m unittest tests.test_hidden tests.test_hall || exit 1
cp broken.py hall/summary.py
! python3 -B -m unittest tests.test_summary
